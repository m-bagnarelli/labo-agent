"""An operator picks the practice a handed-off request was missing (ADR 0072).

The bot hands a request off when a study is not in Nomen or fits several of
its practices (ADR 0070/0071) — with an order photo or without one. From the
dossier an operator picks one Nomen practice per pending line; this module
checks the choice, writes it where the gates and the summary read it, can
remember it for good (`practice_aliases`), and reopens the request so the bot
resumes: missing data, summary, «¿Confirmás el alta?», alta — as usual.

The bot speaks first only inside WhatsApp's 24-hour window since the
patient's last message; outside it the request waits reopened and the bot
resumes when the patient writes again.

The caller holds the conversation lock and commits.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.conversation import CROSS_CUTTING_STATES, ConversationState, can_transition
from app.domain.form import Fact, FormStatus, IntakeForm
from app.models import Conversation, Message, Order
from app.repositories.conversations import ConversationRepository
from app.repositories.outbox import OutboxRepository
from app.repositories.practice_aliases import PracticeAliasRepository
from app.repositories.requests import RequestRepository, to_form

log = structlog.get_logger(__name__)

# Meta's customer-service window: free-form messages only this long after the
# patient's last message.
WHATSAPP_WINDOW = timedelta(hours=24)

PENDING_STATUSES = ("ambiguous", "unknown")


class CannotResolve(ValueError):
    """The case is not waiting for practices, or the choice does not fit it."""


@dataclass(frozen=True)
class PendingPractice:
    as_written: str
    # ambiguous | unknown
    status: str
    candidates: list[dict]


@dataclass(frozen=True)
class Choice:
    as_written: str
    abrev: str


@dataclass(frozen=True)
class Resumed:
    # now: the bot answers right away · next_message: when the patient writes
    resumes: Literal["now", "next_message"]
    state: str


def pending_practices(form: IntakeForm, order: Order | None) -> list[PendingPractice]:
    """The lines a handed-off request still needs a practice for. With an
    order, the gate report on it (ADR 0070); without one, the form's studies
    that have no abbreviation (ADR 0072)."""
    if form.status is not FormStatus.HUMAN:
        return []
    if form.order_read:
        rows = ((order.validated_data or {}).get("practices") if order is not None else None) or []
        return [
            PendingPractice(
                as_written=str(row.get("as_written") or "").strip(),
                status=row["status"],
                candidates=list(row.get("candidates") or []),
            )
            for row in rows
            if isinstance(row, dict) and row.get("status") in PENDING_STATUSES
        ]
    return [
        PendingPractice(
            as_written=p.as_written,
            status="ambiguous" if p.candidates else "unknown",
            candidates=list(p.candidates),
        )
        for p in form.practice_list()
        if not p.abbreviation
    ]


async def resolve_practices(
    session: AsyncSession,
    conversation: Conversation,
    choices: list[Choice],
    *,
    remember: set[str],
    nomen: list[dict],
    tenant_slug: str,
    operator_id: uuid.UUID | None,
) -> Resumed:
    current = ConversationState(conversation.state)
    if current not in CROSS_CUTTING_STATES or not can_transition(
        current, ConversationState.COLLECTING
    ):
        raise CannotResolve(f"conversation is {current.value}, not handed off")
    requests = RequestRepository(session)
    if await requests.get_open(conversation.id) is not None:
        raise CannotResolve("another request is open")
    row = await requests.latest_for_conversation(conversation.id)
    if row is None:
        raise CannotResolve("no request")
    form = to_form(row)
    order = await session.get(Order, form.order_id) if form.order_id else None
    pending = pending_practices(form, order)
    if not pending:
        raise CannotResolve("no practice to resolve")

    by_written = {c.as_written.strip(): c.abrev for c in choices}
    if set(by_written) != {p.as_written for p in pending}:
        raise CannotResolve("every pending line needs exactly one practice")
    chosen: dict[str, dict] = {}
    for written, abrev in by_written.items():
        nomen_row = next((r for r in nomen if str(r.get("Abrev") or "").strip() == abrev), None)
        if nomen_row is None:
            raise CannotResolve(f"{abrev!r} is not in Nomen")
        chosen[written] = nomen_row

    _write_on_form(form, chosen)
    if order is not None:
        _write_on_order(order, chosen)
    aliases = PracticeAliasRepository(session)
    for written in remember & set(chosen):
        row_ = chosen[written]
        await aliases.remember(
            conversation.tenant_id,
            written,
            str(row_["Abrev"]).strip(),
            str(row_.get("Nombre") or ""),
            operator_id,
        )

    listed = "; ".join(f"«{w}» → {r.get('Nombre') or r.get('Abrev')}" for w, r in chosen.items())
    form.resume_note = (
        f"Una persona del laboratorio eligió la práctica: {listed}. El pedido sigue: pedile lo "
        "que falte y llamá a complete_request cuando missing esté vacío. No le cuentes que hubo "
        "una revisión salvo que pregunte."
    )
    form.status = FormStatus.COLLECTING
    await requests.save_form(form)
    await ConversationRepository(session).set_state(
        conversation, ConversationState.COLLECTING.value
    )
    conversation.version += 1

    last_inbound = (
        await session.execute(
            select(func.max(Message.created_at)).where(
                Message.conversation_id == conversation.id, Message.direction == "in"
            )
        )
    ).scalar_one_or_none()
    inside_window = (
        last_inbound is not None
        and (await session.execute(select(func.now()))).scalar_one() - last_inbound
        < WHATSAPP_WINDOW
    )
    if inside_window:
        await OutboxRepository(session).schedule_turn(
            conversation.id, tenant_slug, debounce_seconds=0, max_wait_seconds=0
        )
    log.info(
        "handoff.practices_resolved",
        conversation_id=str(conversation.id),
        lines=len(chosen),
        remembered=len(remember & set(chosen)),
        resumes="now" if inside_window else "next_message",
    )
    return Resumed(resumes="now" if inside_window else "next_message", state=conversation.state)


def _write_on_form(form: IntakeForm, chosen: dict[str, dict]) -> None:
    practices = []
    for p in form.practice_list():
        row = chosen.get(p.as_written)
        if row is not None:
            p = p.model_copy(
                update={
                    "abbreviation": str(row["Abrev"]).strip(),
                    "name": row.get("Nombre"),
                    "code": row.get("Codigo") or None,
                    "candidates": [],
                }
            )
        practices.append(p.model_dump())
    if form.practices is not None:
        form.practices = Fact(value=practices, source=form.practices.source)


def _write_on_order(order: Order, chosen: dict[str, dict]) -> None:
    """The gate report as the choice leaves it: the lines matched, their
    findings gone. The gates run again before the summary anyway."""
    data = dict(order.validated_data or {})
    rows = []
    for row in data.get("practices") or []:
        written = str(row.get("as_written") or "").strip() if isinstance(row, dict) else ""
        nomen_row = chosen.get(written)
        if nomen_row is not None:
            row = {
                "as_written": row.get("as_written"),
                "abbreviation": str(nomen_row["Abrev"]).strip(),
                "codigo": nomen_row.get("Codigo"),
                "name": nomen_row.get("Nombre"),
                "status": "matched",
            }
        rows.append(row)
    data["practices"] = rows
    data["report"] = [
        f
        for f in data.get("report") or []
        if not (
            isinstance(f, dict)
            and f.get("item") == "practice"
            and any(f"{w!r}" in str(f.get("detail") or "") for w in chosen)
        )
    ]
    order.validated_data = data
