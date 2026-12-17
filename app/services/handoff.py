"""Handoff between the agent and humans: DERIVADO_HUMANO (universal safety
net) and CONTROLADO_POR_HUMANO (an operator took over).

These helpers run inside the caller's transaction, so the state change and the
outbox row it produces commit atomically (F0 invariant). Used by the desk
engine (derive on failure/request), the outbox worker (an effect or a send
that died — ADR 0093) and the /admin endpoints (take/return control, finalize
a handed-off case — ADR 0065).
"""

import re
import uuid

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.conversation import (
    CROSS_CUTTING_STATES,
    ConversationState,
    can_transition,
    state_for_form,
)
from app.domain.form import FormStatus
from app.domain.order import OrderStatus
from app.domain.resolution import PROTOCOL_MAX_LENGTH, CaseOutcome, state_after
from app.models import CaseResolution, Conversation, Order, Request
from app.providers.whatsapp import MAX_TEXT_LENGTH, WhatsAppError
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import MessageRepository
from app.repositories.outbox import OUTBOX_TYPE_SEND_TEXT, OutboxRepository
from app.repositories.requests import RequestRepository, to_form
from app.repositories.resolutions import ResolutionRepository
from app.services.desk import choices as options
from app.services.desk import templates

log = structlog.get_logger(__name__)

# Patient-facing copy lives with the other desk templates.
DERIVATION_REPLY = templates.HANDOFF
# «Estoy registrando la orden» goes out only if the alta is still running this
# long after the patient confirmed; a fast alta sends just the closing.
WRITING_NOTICE = "writing"

# Where a long text may be cut, best first: a paragraph, a line, a sentence,
# a word. A run with none of them is cut at the limit.
_BREAKS = tuple(re.compile(p) for p in (r"\n\s*\n", r"\n", r"[.!?…](?=\s)", r"\s"))


class InvalidTransition(RuntimeError):
    """The requested state change is not allowed by the FSM."""


def split_text(body: str, limit: int = MAX_TEXT_LENGTH) -> list[str]:
    """`body` in pieces of at most `limit` characters, cut at the latest
    paragraph, line, sentence or word break that fits (ADR 0093). A body
    that fits is returned whole and untouched."""
    pieces: list[str] = []
    rest = body
    while len(rest) > limit:
        window = rest[:limit]
        cut = limit
        for pattern in _BREAKS:
            ends = [m.end() for m in pattern.finditer(window) if window[: m.start()].strip()]
            if ends:
                cut = ends[-1]
                break
        piece = rest[:cut].rstrip()
        if piece:
            pieces.append(piece)
        rest = rest[cut:].lstrip()
    if rest or not pieces:
        pieces.append(rest)
    return pieces


async def enqueue_reply(
    session: AsyncSession,
    conversation: Conversation,
    body: str,
    source: str = "agent",
    *,
    notice: str | None = None,
    delay_seconds: float = 0,
    choices: dict | None = None,
    operator_id: uuid.UUID | None = None,
) -> None:
    """Queue one outbound text for this conversation in the caller's tx.
    `source` records who wrote it — "agent" (default) or "human" — so the
    operator panel can tell the agent's replies apart from the operator's.
    A `notice` is a delayed bubble that `cancel_pending_notice` can drop
    before it goes out. `choices` (`Choices.to_payload()`) sends the text
    with options to tap (ADR 0078). `operator_id` is the author of a human
    message (ADR 0085), stored on the logged message once it is sent.

    A body longer than WhatsApp takes goes as several texts in order (ADR
    0093), each its own item: a retry never sends a piece twice. Options
    ride on the last piece, cut short enough that their plain-text fallback
    still fits."""
    pieces = split_text(body)
    offered = options.Choices.from_payload(choices)
    if offered is not None:
        room = MAX_TEXT_LENGTH - len(options.fallback_text("", offered))
        if len(pieces[-1]) > room:
            pieces[-1:] = split_text(pieces[-1], room)
    outbox = OutboxRepository(session)
    for index, piece in enumerate(pieces):
        payload = {
            "conversation_id": str(conversation.id),
            "to": conversation.wa_phone,
            "body": piece,
            "source": source,
        }
        if notice:
            payload["notice"] = notice
        if choices and index == len(pieces) - 1:
            payload["choices"] = choices
        if operator_id is not None:
            payload["operator_id"] = str(operator_id)
        await outbox.enqueue(OUTBOX_TYPE_SEND_TEXT, payload, delay_seconds=delay_seconds)


async def derive_to_human(
    session: AsyncSession, conversation: Conversation, reason: str, notify: bool = True
) -> None:
    """Move the conversation to DERIVADO_HUMANO and (by default) tell the
    patient a person will take over. Idempotent: deriving an already-derived
    conversation neither re-transitions nor re-notifies."""
    current = ConversationState(conversation.state)
    if current == ConversationState.DERIVADO_HUMANO:
        return
    # Cross-cutting target: always reachable today. Checked, not asserted:
    # `python -O` strips asserts, and an FSM change must fail loudly here.
    if not can_transition(current, ConversationState.DERIVADO_HUMANO):
        raise InvalidTransition(f"{current} -> DERIVADO_HUMANO")
    await ConversationRepository(session).set_state(
        conversation, ConversationState.DERIVADO_HUMANO.value
    )
    if notify:
        await enqueue_reply(session, conversation, DERIVATION_REPLY)
    log.info(
        "handoff.derived",
        conversation_id=str(conversation.id),
        from_state=current.value,
        reason=reason,
    )


async def give_up(
    session: AsyncSession, conversation_id: uuid.UUID, *, reason: str, notify: bool = True
) -> None:
    """A conversation effect failed for good: derive, close the open form so
    the agent does not resume it, and consume what the patient wrote. With
    `notify` the patient is told a person takes over; without it (a send
    that died, ADR 0093) nothing goes out: the channel itself failed. A
    conversation a person already has keeps its state. Takes the
    conversation lock, so the caller runs it in its own transaction."""
    await ConversationRepository(session).acquire_lock(conversation_id)
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None:
        return
    messages = MessageRepository(session)
    pending = await messages.unhandled_inbound(conversation_id)
    await messages.mark_handled([m.id for m in pending])
    conversation.version += 1
    if ConversationState(conversation.state) in CROSS_CUTTING_STATES:
        return
    requests = RequestRepository(session)
    form = await requests.load_open_form(conversation_id, conversation.tenant_id)
    if form.status is not FormStatus.NONE:
        form.status = FormStatus.HUMAN
        await requests.save_form(form)
    await OutboxRepository(session).cancel_pending_notice(conversation_id, WRITING_NOTICE)
    if notify:
        await enqueue_reply(session, conversation, templates.HANDOFF)
    await derive_to_human(session, conversation, reason=reason, notify=False)


# What the operator reads under a text WhatsApp did not take (ADR 0093), by
# Meta's error code. Anything else shows Meta's own explanation.
_SEND_FAILURES = {
    131047: (
        "Pasaron más de 24 h desde el último mensaje del paciente: WhatsApp no deja "
        "mandarle texto hasta que vuelva a escribir."
    ),
    131030: "El número del paciente no está entre los destinatarios permitidos del número de prueba.",
    131026: "WhatsApp no pudo entregarlo a ese número (puede no tener WhatsApp).",
    190: "WhatsApp rechazó la credencial del sistema. Avisale a soporte.",
}


def send_failure_reason(exc: BaseException | None) -> str:
    """Why a queued text never reached the patient, for the operator."""
    if isinstance(exc, WhatsAppError):
        if exc.retryable:
            return "WhatsApp no respondió después de varios intentos."
        if exc.meta_code in _SEND_FAILURES:
            return _SEND_FAILURES[exc.meta_code]
        if exc.status_code is None:  # refused before asking Meta: no number to send from
            return "La conversación no tiene un número de WhatsApp desde el cual responder."
        detail = exc.meta_detail or str(exc)
        return f"WhatsApp lo rechazó: {detail[:300]}"
    # Not Meta's answer: the send may or may not have gone out.
    return "Falló el envío por un error del sistema; puede que no le haya llegado."


async def take_control(
    session: AsyncSession, conversation: Conversation, operator_id: uuid.UUID
) -> uuid.UUID | None:
    """Operator takes over: the agent goes silent until control returns.
    Taking a conversation another operator holds moves it to this one (ADR
    0085); the caller checks the operator saw who had it. Returns the
    previous holder."""
    current = ConversationState(conversation.state)
    if not can_transition(current, ConversationState.CONTROLADO_POR_HUMANO):
        raise InvalidTransition(f"{current} -> CONTROLADO_POR_HUMANO")
    previous = conversation.controlled_by_operator_id
    await ConversationRepository(session).set_state(
        conversation, ConversationState.CONTROLADO_POR_HUMANO.value
    )
    conversation.controlled_by_operator_id = operator_id
    await session.flush()
    log.info(
        "handoff.taken",
        conversation_id=str(conversation.id),
        from_state=current.value,
        operator_id=str(operator_id),
        taken_from=str(previous) if previous and previous != operator_id else None,
    )
    return previous


async def return_control(session: AsyncSession, conversation: Conversation) -> None:
    """Operator hands the conversation back. The agent resumes on the open
    request (COLLECTING / EXTRACTING / WRITING, or a legacy READY) so the next patient
    turn is not a cold start. A missing, HUMAN or NONE paper lands on
    INICIO; a DONE alta stays DONE. Does not auto-resume from
    DERIVADO_HUMANO — the operator has to take the thread first, and a
    HUMAN request stays closed (ADR 0035)."""
    current = ConversationState(conversation.state)
    if current != ConversationState.CONTROLADO_POR_HUMANO:
        raise InvalidTransition(f"return_control from {current}")
    row = await RequestRepository(session).get_open(conversation.id)
    form = to_form(row) if row is not None else None
    target = state_for_form(form, ConversationState.INICIO)
    await ConversationRepository(session).set_state(conversation, target.value)
    log.info(
        "handoff.returned",
        conversation_id=str(conversation.id),
        to_state=target.value,
        request_status=form.status.value if form else None,
        request_id=str(form.id) if form and form.id else None,
    )


class InvalidResolution(ValueError):
    """The finalize request itself is malformed (e.g. no protocol)."""


def _is_human_case(state: ConversationState) -> bool:
    """States an operator closes with «Finalizar»: a handed-off case, a taken
    one, or a preingreso waiting for the manual LabWin load (ADR 0065/0100)."""
    return state in CROSS_CUTTING_STATES or state is ConversationState.PREINGRESO


async def finalize_case(
    session: AsyncSession,
    conversation: Conversation,
    outcome: CaseOutcome,
    *,
    protocol: str | None = None,
    operator_id: uuid.UUID | None = None,
) -> CaseResolution:
    """Operator closes a handed-off case (ADR 0065). The caller holds the
    conversation lock.

    Allowed from DERIVADO_HUMANO, CONTROLADO_POR_HUMANO or PREINGRESO. Closes
    any open request (DONE for a hand-loaded order, HUMAN otherwise) so the agent does
    not resume it; a hand-loaded order is stamped `loaded` with the protocol,
    found through the case's request (never "the latest order"). Nothing is
    written to LabWin or `labwin_writes`, and no message goes to the patient:
    the operator writes their own. Pending inbound is marked handled and
    `version` bumps, so a turn already queued or in flight replies to nothing.
    """
    if outcome is CaseOutcome.ABANDONED:
        # The system's close of an idle request (ADR 0090), not an operator's.
        raise InvalidResolution("abandoned is not an operator outcome")
    current = ConversationState(conversation.state)
    target = state_after(outcome)
    if not _is_human_case(current) or not can_transition(current, target):
        raise InvalidTransition(f"finalize from {current}")
    protocol = (protocol or "").strip() or None
    if outcome is CaseOutcome.LOADED_BY_HAND:
        if protocol is None:
            raise InvalidResolution("protocol required for loaded_by_hand")
        if len(protocol) > PROTOCOL_MAX_LENGTH:
            raise InvalidResolution("protocol too long")
    else:
        protocol = None

    requests = RequestRepository(session)
    request: Request | None = await requests.get_open(conversation.id)
    if request is not None and request.status == FormStatus.WRITING.value:
        # The LabWin write is in flight and would land after the close; its
        # outcome reaches the operator (the thread is theirs), then finalize.
        raise InvalidTransition("finalize while the LabWin write is in flight")
    if request is not None:
        request.status = (
            FormStatus.DONE.value
            if outcome is CaseOutcome.LOADED_BY_HAND
            else FormStatus.HUMAN.value
        )
    else:
        # The case is the handed-off request. A latest one that is DONE is an
        # earlier alta: this derive came from general chat and has no request.
        # One already closed here belongs to an earlier case.
        latest = await requests.latest_for_conversation(conversation.id)
        request = (
            latest
            if latest is not None
            and latest.status == FormStatus.HUMAN.value
            and not await ResolutionRepository(session).exists_for_request(latest.id)
            else None
        )

    order_id = request.order_id if request is not None else None
    if outcome is CaseOutcome.LOADED_BY_HAND and order_id is not None:
        order = await session.get(Order, order_id)
        if order is not None:
            order.status = OrderStatus.LOADED.value
            order.labwin_numero = protocol

    messages = MessageRepository(session)
    pending = await messages.unhandled_inbound(conversation.id)
    await messages.mark_handled([m.id for m in pending])

    resolution = CaseResolution(
        conversation_id=conversation.id,
        request_id=request.id if request is not None else None,
        order_id=order_id,
        operator_id=operator_id,
        outcome=outcome.value,
        protocol=protocol,
        from_state=current.value,
    )
    await ResolutionRepository(session).add(resolution)
    await ConversationRepository(session).set_state(conversation, target.value)
    conversation.version += 1
    log.info(
        "handoff.finalized",
        conversation_id=str(conversation.id),
        from_state=current.value,
        to_state=target.value,
        outcome=outcome.value,
        request_id=str(request.id) if request is not None else None,
        order_id=str(order_id) if order_id is not None else None,
    )
    return resolution
