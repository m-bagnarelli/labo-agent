"""DB mode: reads `messages` / `conversations` / `orders` for a tenant and
date range from `REPLAY_DATABASE_URL` — a separate env var from the app's own
`DATABASE_URL` on purpose, so a replay run can never accidentally point at
whatever database the app process is configured for.

The session is opened read-only at the Postgres level
(`default_transaction_read_only=on`, set as an asyncpg connection parameter —
not just a SQLAlchemy-side convention), and `assert_read_only` confirms it
before a single query runs. A stray write anywhere in this module — there is
none, by inspection, but the point of the assertion is to not have to trust
that forever — would raise `InFailedSqlTransactionError` from Postgres
itself, not silently succeed against a database this tool must only read.

This module never talks to staging from this environment: the Cloud Agent VM
cannot reach it (see the ADR). It is written and exercised against the local
Postgres the install script provisions, with a synthetic conversation seeded
by hand — see the ADR's "Testing" section for exactly how — and is meant to
be run by Mariano from his laptop against a **read-only** staging role.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.domain.tenant import Sede as SedeConfig
from app.domain.tenant import Tenant as TenantConfig
from app.models import Conversation, Message, Order, Tenant

from .models import OldReply, ReplayTurn


class ReplayDatabaseError(RuntimeError):
    """The replay database is missing, misconfigured, or not read-only."""


def _normalize_url(url: str) -> str:
    """Same rewrite as `Settings._normalize_database_url`, duplicated rather
    than imported: this module must not depend on `app.config.get_settings`,
    which reads the app's own `DATABASE_URL` — the one env var this tool is
    built to never touch."""
    scheme, sep, rest = url.partition("://")
    if sep and scheme in ("postgres", "postgresql"):
        return f"postgresql+asyncpg://{rest}"
    return url


def resolve_database_url(cli_override: str | None) -> str:
    url = cli_override or os.environ.get("REPLAY_DATABASE_URL")
    if not url:
        raise ReplayDatabaseError(
            "REPLAY_DATABASE_URL is not set (and no --database-url given). "
            "Point it at a read-only role — never the app's own DATABASE_URL."
        )
    return _normalize_url(url)


def build_readonly_engine(database_url: str):
    """`default_transaction_read_only=on` at the Postgres session level: every
    transaction this connection opens, including ones this module forgets to
    mark explicitly, is read-only. `pool_pre_ping` because this engine is
    typically used for one short run, not a long-lived server."""
    return create_async_engine(
        database_url,
        pool_pre_ping=True,
        connect_args={"server_settings": {"default_transaction_read_only": "on"}},
    )


async def assert_read_only(engine) -> None:
    """Fail loudly before any query if the connection did not actually come
    up read-only — a role without the right default, or a pooler that drops
    `server_settings`, must stop the run rather than silently allow writes."""
    async with engine.connect() as conn:
        value = (await conn.execute(text("SHOW transaction_read_only"))).scalar_one()
    if str(value).strip().lower() not in ("on", "true"):
        raise ReplayDatabaseError(
            f"replay database session is not read-only (transaction_read_only={value!r}); "
            "refusing to run. Check REPLAY_DATABASE_URL points at a read-only role."
        )


@dataclass(frozen=True)
class DbConversation:
    conversation_id: str
    tenant_slug: str
    # Raw WhatsApp id, deliberately not redacted here: `--unmask` is a
    # single flag governing every masking decision, applied once in
    # report.py. Never printed, logged, or written anywhere else in this
    # module.
    wa_phone: str
    final_old_state: str
    turns: list[ReplayTurn]
    old_replies: dict[str, OldReply]  # keyed by ReplayTurn.wa_message_id


async def get_tenant_row(session: AsyncSession, tenant_slug: str) -> Tenant:
    tenant = (
        await session.execute(select(Tenant).where(Tenant.slug == tenant_slug))
    ).scalar_one_or_none()
    if tenant is None:
        raise ReplayDatabaseError(f"tenant {tenant_slug!r} not found in the replay database")
    return tenant


async def build_tenant_config(session: AsyncSession, tenant: Tenant) -> TenantConfig:
    """Minimal `Tenant`/`Sede` config built from the DB rows themselves —
    replay never reads `tenants.json`, so a tenant seeded any way (including
    the local install script's) works the same as one loaded from config."""
    from app.models import Sede as SedeRow

    sedes = (
        (await session.execute(select(SedeRow).where(SedeRow.tenant_id == tenant.id)))
        .scalars()
        .all()
    )
    return TenantConfig(
        id=tenant.slug,
        name=tenant.name,
        wa_phone_number_id=tenant.wa_phone_number_id,
        sedes=[
            SedeConfig(
                id=sede.slug,
                name=sede.name,
                labwin_base_url=sede.labwin_base_url,
                labwin_bearer_token=sede.labwin_bearer_token,
                address=sede.address,
                opening_hours=sede.opening_hours,
            )
            for sede in sedes
        ],
    )


async def load_conversations(
    session: AsyncSession,
    tenant_slug: str,
    tenant: Tenant,
    since: datetime | None,
    until: datetime | None,
    limit: int | None,
) -> list[DbConversation]:
    """One `DbConversation` per conversation with at least one inbound
    message in `[since, until)`. Orders are matched to their originating
    photo by `wa_message_id` (the same idempotency key `OrderRepository`
    uses), and their raw `extraction` seeds a synthetic "extraction_outcome"
    turn — see the module docstring on why replay never re-runs vision."""
    # Deliberately not filtered by `conversations.created_at`: a conversation
    # started before `since` can still have a message inside the window.
    # Messages are what get date-filtered, below; this is just the candidate
    # set, capped by `limit` for a first run against an unknown tenant size.
    conv_stmt = (
        select(Conversation)
        .where(Conversation.tenant_id == tenant.id)
        .order_by(Conversation.created_at)
    )
    if limit is not None:
        conv_stmt = conv_stmt.limit(limit)
    conversations = (await session.execute(conv_stmt)).scalars().all()

    results: list[DbConversation] = []
    for conversation in conversations:
        msg_stmt = (
            select(Message)
            .where(Message.conversation_id == conversation.id)
            .order_by(Message.created_at, Message.id)
        )
        if since is not None:
            msg_stmt = msg_stmt.where(Message.created_at >= since)
        if until is not None:
            msg_stmt = msg_stmt.where(Message.created_at < until)
        messages = (await session.execute(msg_stmt)).scalars().all()
        inbound = [m for m in messages if m.direction == "in"]
        if not inbound:
            continue

        orders = (
            (
                await session.execute(
                    select(Order)
                    .where(Order.conversation_id == conversation.id)
                    .order_by(Order.created_at)
                )
            )
            .scalars()
            .all()
        )
        extraction_by_wa_id = {
            order.wa_message_id: order.extraction
            for order in orders
            if order.wa_message_id and order.extraction
        }

        turns: list[ReplayTurn] = []
        old_replies: dict[str, OldReply] = {}
        for index, message in enumerate(messages):
            if message.direction != "in":
                continue
            turn_type = message.type if message.type in ("text", "image") else "text"
            turn = ReplayTurn(
                type=turn_type,
                text=message.content if turn_type == "text" else None,
                media_id=message.media_ref if turn_type == "image" else None,
                wa_message_id=message.wa_message_id or f"no-wa-id-{message.id}",
            )
            turns.append(turn)

            # Outbound replies belong to this turn up to (not including) the
            # next inbound message.
            following_out: list[Message] = []
            for later in messages[index + 1 :]:
                if later.direction == "in":
                    break
                following_out.append(later)

            extraction = extraction_by_wa_id.get(message.wa_message_id)
            is_split_photo_turn = turn_type == "image" and extraction is not None
            # A photo turn produces two beats in the real pipeline (ADR
            # 0011): the synchronous ack (first outbound message), then the
            # extraction outcome, applied later by the outbox worker. Only
            # the first belongs to *this* turn's old_reply when the turn is
            # about to be split into an "extraction_outcome" turn below;
            # otherwise (no matching order — extraction never completed, or
            # this is not a photo) every outbound message up to the next
            # inbound one is this turn's own reply.
            own_out = following_out[:1] if is_split_photo_turn else following_out
            reply_text = "\n---\n".join(m.content for m in own_out if m.content) or None
            old_replies[turn.wa_message_id] = OldReply(
                text=reply_text,
                note=None
                if reply_text is not None
                else "no outbound message recorded for this turn",
            )

            if is_split_photo_turn:
                outcome_id = f"{turn.wa_message_id}::extraction_outcome"
                turns.append(
                    ReplayTurn(
                        type="extraction_outcome",
                        wa_message_id=outcome_id,
                        order_extraction=extraction,
                    )
                )
                # Everything after the ack is this outcome's.
                outcome_replies = following_out[1:]
                outcome_text = (
                    "\n---\n".join(m.content for m in outcome_replies if m.content) or None
                )
                old_replies[outcome_id] = OldReply(
                    text=outcome_text,
                    note=(
                        None
                        if outcome_text is not None
                        else "no post-extraction outbound message recorded"
                    ),
                )

        results.append(
            DbConversation(
                conversation_id=str(conversation.id),
                tenant_slug=tenant_slug,
                wa_phone=conversation.wa_phone,
                final_old_state=conversation.state,
                turns=turns,
                old_replies=old_replies,
            )
        )
    return results


def build_sessionmaker(engine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)
