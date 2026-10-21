"""An operator picks the practice a handed-off request was missing (ADR 0073).

The bot hands a request off when a study is not in Nomen or fits several of
its practices (ADR 0070/0071) — with an order photo or without one. From the
dossier an operator picks the Nomen practices of each pending line — one, or
several for a study LabWin loads as several (ADR 0079) — or removes a line
that names no study of its own; this module checks the choice, writes it
where the gates and the summary read it, can remember a pick for good
(`practice_aliases`), and
reopens the request so the bot resumes: missing data, summary, «¿Confirmás el
alta?», alta — as usual.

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
    # One practice, or several for a study LabWin loads as several (ADR 0079).
    abrevs: tuple[str, ...]


def practices_in_nomen(abrevs, nomen: list[dict]) -> list[dict]:
    """The Nomen row of each abbreviation, in order and once each; raises
    CannotResolve for an empty list or one Nomen does not have."""
    rows: list[dict] = []
    for abrev in dict.fromkeys(a.strip() for a in abrevs if a and a.strip()):
        row = next((r for r in nomen if str(r.get("Abrev") or "").strip() == abrev), None)
        if row is None:
            raise CannotResolve(f"{abrev!r} is not in Nomen")
        rows.append(row)
    if not rows:
        raise CannotResolve("no practice chosen")
    return rows


@dataclass(frozen=True)
class Resumed:
    # now: the bot answers right away · next_message: when the patient writes
    resumes: Literal["now", "next_message"]
    state: str
    # Laboratories a «Guardar como sinónimo» wrote to: their bot tables refresh.
    remembered_in: tuple[str, ...] = ()


def pending_practices(form: IntakeForm, order: Order | None) -> list[PendingPractice]:
    """The lines a handed-off request still needs a practice for. With an
    order, the gate report on it (ADR 0070); without one, the form's studies
    that have no abbreviation (ADR 0073)."""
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
    removed: set[str] | None = None,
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

    by_written = {c.as_written.strip(): c.abrevs for c in choices}
    removed = {r.strip() for r in removed or ()}
    if removed & set(by_written):
        raise CannotResolve("a line is both chosen and removed")
    if set(by_written) | removed != {p.as_written for p in pending}:
        raise CannotResolve("every pending line needs exactly one practice or removal")
    if not by_written and not _resolved_lines(form, order):
        raise CannotResolve("no practice left on the request")
    chosen = {written: practices_in_nomen(abrevs, nomen) for written, abrevs in by_written.items()}

    _write_on_form(form, chosen, removed)
    if order is not None:
        _write_on_order(order, chosen, removed)
    aliases = PracticeAliasRepository(session)
    remembered_in: set[str] = set()
    for written in remember & set(chosen):
        # Synonyms are global: every laboratory that can hold it (ADR 0079 amendment).
        remembered_in.update(
            await aliases.remember_everywhere(
                conversation.tenant_id,
                written,
                [(str(r["Abrev"]).strip(), str(r.get("Nombre") or "")) for r in chosen[written]],
                operator_id,
            )
        )

    done = []
    if chosen:
        listed = "; ".join(
            f"«{w}» → " + " + ".join(str(r.get("Nombre") or r.get("Abrev")) for r in rows)
            for w, rows in chosen.items()
        )
        done.append(f"eligió la práctica: {listed}")
    if removed:
        done.append(
            "quitó del pedido, porque no es un estudio aparte: "
            + "; ".join(f"«{w}»" for w in sorted(removed))
        )
    form.resume_note = (
        f"Una persona del laboratorio {' y '.join(done)}. El pedido sigue: pedile lo "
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
        removed=len(removed),
        remembered=len(remember & set(chosen)),
        resumes="now" if inside_window else "next_message",
    )
    return Resumed(
        resumes="now" if inside_window else "next_message",
        state=conversation.state,
        remembered_in=tuple(sorted(remembered_in)),
    )


def _resolved_lines(form: IntakeForm, order: Order | None) -> int:
    """The lines already matched to a Nomen practice: what is left on the
    request if every pending line is removed."""
    if form.order_read:
        rows = ((order.validated_data or {}).get("practices") if order is not None else None) or []
        return sum(1 for r in rows if isinstance(r, dict) and r.get("status") == "matched")
    return sum(1 for p in form.practice_list() if p.abbreviation)


def _write_on_form(form: IntakeForm, chosen: dict[str, list[dict]], removed: set[str]) -> None:
    """A chosen line becomes one entry per practice, under its `as_written`."""
    practices = []
    for p in form.practice_list(include_removed=True):
        if p.as_written in removed:
            p = p.model_copy(update={"removed": True, "candidates": []})
        rows = chosen.get(p.as_written)
        if not rows:
            practices.append(p.model_dump())
            continue
        practices.extend(
            p.model_copy(
                update={
                    "abbreviation": str(row["Abrev"]).strip(),
                    "name": row.get("Nombre"),
                    "code": row.get("Codigo") or None,
                    "candidates": [],
                }
            ).model_dump()
            for row in rows
        )
    if form.practices is not None:
        form.practices = Fact(value=practices, source=form.practices.source)


def _write_on_order(order: Order, chosen: dict[str, list[dict]], removed: set[str]) -> None:
    """The gate report as the choice leaves it: the lines matched or removed,
    their findings gone. The gates run again before the summary anyway."""
    data = dict(order.validated_data or {})
    rows = []
    for row in data.get("practices") or []:
        written = str(row.get("as_written") or "").strip() if isinstance(row, dict) else ""
        nomen_rows = chosen.get(written)
        if nomen_rows:
            rows.extend(
                {
                    "as_written": row.get("as_written"),
                    "abbreviation": str(nomen_row["Abrev"]).strip(),
                    "codigo": nomen_row.get("Codigo"),
                    "name": nomen_row.get("Nombre"),
                    "status": "matched",
                }
                for nomen_row in nomen_rows
            )
            continue
        if written in removed:
            row = {**row, "status": "removed", "candidates": []}
        rows.append(row)
    data["practices"] = rows
    data["report"] = [
        f
        for f in data.get("report") or []
        if not (
            isinstance(f, dict)
            and f.get("item") == "practice"
            and any(f"{w!r}" in str(f.get("detail") or "") for w in {*chosen, *removed})
        )
    ]
    order.validated_data = data
