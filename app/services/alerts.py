"""Failure alerts for the developers, in Slack (ADR 0095).

Slack is the builders' channel, not the laboratory's: what lands here is a
technical failure someone on the team should look at, never an operational
notice for the front desk (an unattended case belongs in the panel).

Five kinds:

- ``dead_letter``: an outbox item gave up after its retries (a turn, a photo,
  a LabWin write; for those the patient was handed to a person);
- ``labwin_write_failed``: the alta did not reach LabWin;
- ``whatsapp_refused``: Meta refused a text for good (an expired token stops
  every send);
- ``model_account``: Anthropic refuses our account (no credits, a bad key, a
  model we may not use) — no turn and no photo works until someone fixes it;
- ``queue_stuck``: due items wait well past their time — the worker is down
  or wedged.

The first four are raised in the transaction that records the failure, as a
``slack_alert`` outbox item, so an alert is never lost to a Slack outage. The
stuck queue cannot go through the queue it reports on: ``QueueWatch`` posts
it directly. Alerts of one kind (``key``) are posted at most once every
``REPEAT_WINDOW``; the next one says how many were held back. Nothing about
the patient goes out: the kind, the laboratory, a redacted error and a link
to the conversation in the panel. Off unless ``SLACK_ALERTS_CHANNEL`` is set.
"""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.models import Conversation, OutboxItem, Tenant
from app.providers.slack import SlackChannel, SlackError, SlackNotifier
from app.redact import redact_text
from app.repositories.outbox import (
    OUTBOX_TYPE_SLACK_ALERT,
    OUTBOX_TYPE_SLACK_REPORT,
    STATUS_PENDING,
    STATUS_PROCESSING,
    OutboxRepository,
)

log = structlog.get_logger(__name__)

DEAD_LETTER = "dead_letter"
LABWIN_WRITE_FAILED = "labwin_write_failed"
WHATSAPP_REFUSED = "whatsapp_refused"
MODEL_ACCOUNT = "model_account"
QUEUE_STUCK = "queue_stuck"

# One message per kind in this window; the rest are counted into the next.
REPEAT_WINDOW = timedelta(minutes=15)
# A stuck queue is said again only this often while it stays stuck.
STUCK_REPEAT = timedelta(minutes=30)
# Meta's code for an expired or invalid access token: every send fails.
META_TOKEN_INVALID = 190
# Refusals that are the conversation's, not a failure: past WhatsApp's 24 h
# window free text is refused by design (ADR 0090), and the thread says so.
_EXPECTED_REFUSALS = frozenset({131047})
_DETAIL_MAX = 300

_TITLES = {
    DEAD_LETTER: "Una tarea de la cola se dio por perdida",
    LABWIN_WRITE_FAILED: "Falló el alta en LabWin",
    WHATSAPP_REFUSED: "WhatsApp rechazó un mensaje",
    MODEL_ACCOUNT: "Anthropic rechaza la cuenta",
    QUEUE_STUCK: "La cola está trabada",
}

# Slack's own items never alert through Slack: a dead post would loop.
_SILENT_TYPES = frozenset({OUTBOX_TYPE_SLACK_ALERT, OUTBOX_TYPE_SLACK_REPORT})


class Alerts:
    """Raises alerts inside the caller's transaction. A no-op when the alerts
    channel is not configured, so nothing piles up in the outbox."""

    def __init__(self, settings: Settings):
        self.enabled = settings.slack_alerts_configured()

    async def dead_letter(
        self,
        session: AsyncSession,
        item_type: str,
        error: str,
        conversation_id: uuid.UUID | None,
        *,
        derived: bool,
    ) -> None:
        if item_type in _SILENT_TYPES:
            return
        detail = f"Tipo `{item_type}`: {error}"
        if derived:
            detail += "\nLa conversación pasó a una persona."
        await self._raise(
            session, DEAD_LETTER, f"{DEAD_LETTER}:{item_type}", detail, conversation_id
        )

    async def labwin_write_failed(
        self, session: AsyncSession, error: str, conversation_id: uuid.UUID
    ) -> None:
        detail = f"{error}\nLa conversación pasó a una persona."
        await self._raise(
            session, LABWIN_WRITE_FAILED, LABWIN_WRITE_FAILED, detail, conversation_id
        )

    async def whatsapp_refused(
        self,
        session: AsyncSession,
        reason: str,
        meta_code: int | None,
        conversation_id: uuid.UUID | None,
    ) -> None:
        if meta_code in _EXPECTED_REFUSALS:
            return
        if meta_code == META_TOKEN_INVALID:
            reason = (
                "El token de WhatsApp venció o es inválido: no sale ningún mensaje hasta "
                f"cambiarlo (WA_ACCESS_TOKEN). {reason}"
            )
        key = f"{WHATSAPP_REFUSED}:{meta_code or 'other'}"
        await self._raise(session, WHATSAPP_REFUSED, key, reason, conversation_id)

    async def model_account(
        self, session: AsyncSession, error: str, conversation_id: uuid.UUID | None
    ) -> None:
        detail = (
            "No se lee ninguna orden ni se contesta ningún turno hasta resolverlo "
            f"(créditos, ANTHROPIC_API_KEY o modelo). {error}\n"
            "La conversación pasó a una persona."
        )
        await self._raise(session, MODEL_ACCOUNT, MODEL_ACCOUNT, detail, conversation_id)

    async def _raise(
        self,
        session: AsyncSession,
        kind: str,
        key: str,
        detail: str,
        conversation_id: uuid.UUID | None,
    ) -> None:
        if not self.enabled:
            return
        tenant = None
        if conversation_id is not None:
            tenant = (
                await session.execute(
                    select(Tenant.slug)
                    .join(Conversation, Conversation.tenant_id == Tenant.id)
                    .where(Conversation.id == conversation_id)
                )
            ).scalar_one_or_none()
        await OutboxRepository(session).enqueue(
            OUTBOX_TYPE_SLACK_ALERT,
            {
                "kind": kind,
                "key": key,
                # Not `conversation_id`: that would bind the alert to the
                # conversation (serial order, `/reset` purge).
                "conversation": str(conversation_id) if conversation_id else None,
                "tenant": tenant,
                "detail": _clip(redact_text(detail)),
            },
        )
        log.info("alert.raised", kind=kind, key=key)


async def deliver(
    sessionmaker: async_sessionmaker[AsyncSession],
    slack: SlackNotifier,
    settings: Settings,
    item_id: int,
) -> None:
    """Post one ``slack_alert`` item, or hold it back when the same kind was
    posted inside ``REPEAT_WINDOW``. A held-back item is counted into the next
    message of its kind."""
    if not slack.enabled(SlackChannel.ALERTS):
        log.info("slack.disabled", channel=SlackChannel.ALERTS.value)
        return
    async with sessionmaker() as session, session.begin():
        item = await session.get(OutboxItem, item_id)
        if item is None:
            return
        payload = dict(item.payload)
        last_posted = await _last_posted(session, payload["key"], item_id)
        if last_posted is not None and item.created_at - last_posted < REPEAT_WINDOW:
            item.payload = {**payload, "held": True}
            log.info("alert.held", key=payload["key"])
            return
        held = await _held_since(session, payload["key"], item_id, last_posted)
    text = _message(
        settings,
        payload["kind"],
        payload.get("detail") or "",
        tenant=payload.get("tenant"),
        conversation=payload.get("conversation"),
        held=held,
    )
    await slack.post(SlackChannel.ALERTS, text)
    async with sessionmaker() as session, session.begin():
        item = await session.get(OutboxItem, item_id)
        if item is not None:
            item.payload = {**dict(item.payload), "posted": True}
    log.info("alert.posted", kind=payload["kind"], held=held)


async def _last_posted(session: AsyncSession, key: str, before_id: int) -> datetime | None:
    return (
        await session.execute(
            select(func.max(OutboxItem.created_at)).where(
                OutboxItem.type == OUTBOX_TYPE_SLACK_ALERT,
                OutboxItem.id != before_id,
                OutboxItem.payload["key"].astext == key,
                OutboxItem.payload["posted"].astext == "true",
            )
        )
    ).scalar_one_or_none()


async def _held_since(
    session: AsyncSession, key: str, before_id: int, since: datetime | None
) -> int:
    stmt = select(func.count()).where(
        OutboxItem.type == OUTBOX_TYPE_SLACK_ALERT,
        OutboxItem.id < before_id,
        OutboxItem.payload["key"].astext == key,
        OutboxItem.payload["held"].astext == "true",
    )
    if since is not None:
        stmt = stmt.where(OutboxItem.created_at > since)
    return (await session.execute(stmt)).scalar_one()


def _message(
    settings: Settings,
    kind: str,
    detail: str,
    *,
    tenant: str | None = None,
    conversation: str | None = None,
    held: int = 0,
) -> str:
    lines = [f"🔴 *[{settings.environment}] {_TITLES.get(kind, kind)}*"]
    if tenant:
        lines.append(f"Laboratorio: `{tenant}`")
    if detail:
        lines.append(detail)
    if conversation and settings.admin_ui_public_url:
        link = f"{settings.admin_ui_public_url.rstrip('/')}/#/conversaciones/{conversation}"
        lines.append(f"<{link}|Abrir en la consola>")
    if held:
        lines.append(f"_+{held} iguales desde el último aviso._")
    return "\n".join(lines)


def _clip(text: str) -> str:
    return text if len(text) <= _DETAIL_MAX else text[: _DETAIL_MAX - 1] + "…"


class QueueWatch:
    """Tells Slack, directly, when due outbox items wait past
    ``queue_stuck_minutes``, and once more when the queue moves again. Runs in
    the API process next to the worker (ADR 0003); a dead process is
    Railway's alert to give, not this one's."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        settings: Settings,
        slack: SlackNotifier,
    ):
        self._sessionmaker = sessionmaker
        self._settings = settings
        self._slack = slack
        self._stopping = asyncio.Event()
        self._stuck_since_posted: datetime | None = None

    async def run_forever(self) -> None:
        log.info("queue_watch.started", interval=self._settings.queue_watch_interval_seconds)
        while not self._stopping.is_set():
            try:
                await self.check()
            except Exception:  # the watch must never die on one bad pass
                log.exception("queue_watch.failed")
            try:
                await asyncio.wait_for(
                    self._stopping.wait(), timeout=self._settings.queue_watch_interval_seconds
                )
            except TimeoutError:
                pass

    def stop(self) -> None:
        self._stopping.set()

    async def check(self, now: datetime | None = None) -> None:
        now = now or datetime.now(UTC)
        late, oldest = await self._late_items(now)
        if late:
            log.error("queue.stuck", late=late, oldest_minutes=oldest)
            posted = self._stuck_since_posted
            if posted is None or now - posted >= STUCK_REPEAT:
                detail = (
                    f"{late} tarea(s) esperan más de {self._settings.queue_stuck_minutes:g} min; "
                    f"la más atrasada, {oldest} min. ¿Está corriendo el worker?"
                )
                if await self._post(_message(self._settings, QUEUE_STUCK, detail)):
                    self._stuck_since_posted = now
        elif self._stuck_since_posted is not None:
            text = f"✅ *[{self._settings.environment}] La cola volvió a andar*"
            if await self._post(text):
                self._stuck_since_posted = None

    async def _late_items(self, now: datetime) -> tuple[int, int]:
        """How many items are past due by the threshold, and how many minutes
        the latest of them is late. Slack's own items are left out: a Slack
        outage is not a stuck queue."""
        cutoff = now - timedelta(minutes=self._settings.queue_stuck_minutes)
        due_at = func.coalesce(OutboxItem.locked_until, OutboxItem.next_retry_at)
        async with self._sessionmaker() as session:
            count, earliest = (
                await session.execute(
                    select(func.count(), func.min(due_at)).where(
                        OutboxItem.type.not_in(_SILENT_TYPES),
                        or_(
                            (OutboxItem.status == STATUS_PENDING)
                            & (OutboxItem.next_retry_at < cutoff),
                            (OutboxItem.status == STATUS_PROCESSING)
                            & (OutboxItem.locked_until < cutoff),
                        ),
                    )
                )
            ).one()
        if not count:
            return 0, 0
        return count, int((now - earliest).total_seconds() // 60)

    async def _post(self, text: str) -> bool:
        if not self._slack.enabled(SlackChannel.ALERTS):
            return False
        try:
            await self._slack.post(SlackChannel.ALERTS, text)
        except SlackError as exc:
            log.warning("queue_watch.post_failed", error=str(exc))
            return False
        return True
