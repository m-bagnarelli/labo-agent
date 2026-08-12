"""Handoff between the agent and humans: DERIVADO_HUMANO (universal safety
net) and CONTROLADO_POR_HUMANO (an operator took over).

These helpers run inside the caller's transaction, so the state change and the
outbox row it produces commit atomically (F0 invariant). Used by the inbound
pipeline (derive on failure/request) and by the /admin endpoints (take/return
control) in the next increment.
"""

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.conversation import ConversationState, can_transition
from app.models import Conversation
from app.repositories.conversations import ConversationRepository
from app.repositories.outbox import OUTBOX_TYPE_SEND_TEXT, OutboxRepository

log = structlog.get_logger(__name__)

# Patient-facing copy is rioplatense Spanish.
DERIVATION_REPLY = (
    "Ya le pasé tu consulta a una persona del laboratorio para que te responda bien. "
    "Te van a estar contactando por acá. ¡Gracias por la paciencia!"
)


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
    """Operator hands the conversation back; the agent resumes in
    CONSULTA_GENERAL (simple default — any state is reachable from
    CONTROLADO_POR_HUMANO, but general-query mode is always safe)."""
    current = ConversationState(conversation.state)
    if current != ConversationState.CONTROLADO_POR_HUMANO:
        raise InvalidTransition(f"return_control from {current}")
    await ConversationRepository(session).set_state(
        conversation, ConversationState.CONSULTA_GENERAL.value
    )
    log.info("handoff.returned", conversation_id=str(conversation.id))
