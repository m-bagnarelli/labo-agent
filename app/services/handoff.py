"""Handoff between the agent and humans: DERIVADO_HUMANO (universal safety
net) and CONTROLADO_POR_HUMANO (an operator took over).

These helpers run inside the caller's transaction, so the state change and the
outbox row it produces commit atomically (F0 invariant). Used by the inbound
pipeline (derive on failure/request) and by the /admin endpoints (take/return
control) in the next increment.
"""

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.conversation import ConversationState, can_transition, state_for_form
from app.models import Conversation
from app.repositories.conversations import ConversationRepository
from app.repositories.outbox import OUTBOX_TYPE_SEND_TEXT, OutboxRepository
from app.repositories.requests import RequestRepository, to_form
from app.services.desk import templates

log = structlog.get_logger(__name__)

# Patient-facing copy lives with the other desk templates.
DERIVATION_REPLY = templates.HANDOFF


class InvalidTransition(RuntimeError):
    """The requested state change is not allowed by the FSM."""


async def enqueue_reply(
    session: AsyncSession, conversation: Conversation, body: str, source: str = "agent"
) -> None:
    """Queue one outbound text for this conversation in the caller's tx.
    `source` records who wrote it — "agent" (default) or "human" — so the
    operator panel can tell the agent's replies apart from the operator's."""
    await OutboxRepository(session).enqueue(
        OUTBOX_TYPE_SEND_TEXT,
        {
            "conversation_id": str(conversation.id),
            "to": conversation.wa_phone,
            "body": body,
            "source": source,
        },
    )


async def derive_to_human(
    session: AsyncSession, conversation: Conversation, reason: str, notify: bool = True
) -> None:
    """Move the conversation to DERIVADO_HUMANO and (by default) tell the
    patient a person will take over. Idempotent: deriving an already-derived
    conversation neither re-transitions nor re-notifies."""
    current = ConversationState(conversation.state)
    if current == ConversationState.DERIVADO_HUMANO:
        return
    # Cross-cutting target: always reachable (can_transition guarantees it).
    assert can_transition(current, ConversationState.DERIVADO_HUMANO)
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


async def take_control(session: AsyncSession, conversation: Conversation) -> None:
    """Operator takes over: the agent goes silent until control returns."""
    current = ConversationState(conversation.state)
    if not can_transition(current, ConversationState.CONTROLADO_POR_HUMANO):
        raise InvalidTransition(f"{current} -> CONTROLADO_POR_HUMANO")
    await ConversationRepository(session).set_state(
        conversation, ConversationState.CONTROLADO_POR_HUMANO.value
    )
    log.info("handoff.taken", conversation_id=str(conversation.id), from_state=current.value)


async def return_control(session: AsyncSession, conversation: Conversation) -> None:
    """Operator hands the conversation back. The agent resumes on the open
    request (COLLECTING / READY / EXTRACTING / WRITING) so the next patient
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
