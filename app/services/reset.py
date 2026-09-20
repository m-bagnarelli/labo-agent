"""Conversation reset — the `/reset` dev command (ADR 0016).

Wipes one conversation back to a first-contact state so a tester can re-run a
flow from scratch without hand-editing the staging database. Gated out of
production by the caller; nothing in the patient-facing pipeline calls this.

Two invariants are deliberately bypassed here, which is why the whole feature
lives behind an environment flag:

- `messages` is append-only everywhere else (see that repository's docstring).
- The FSM move to INICIO skips `can_transition`: INICIO is unreachable from
  every state a tester actually gets stuck in (app/domain/conversation.py),
  so a validated transition could not do this job.

The purge order is strict — no foreign key in this schema declares
ON DELETE CASCADE, so children must go before parents:
outbox → labwin_writes → requests → orders → turn_debug → messages → conversation update.

The `conversations` row itself is updated in place, not deleted: the outbox
worker's `append_outbound` has an FK to it, so deleting the row would break the
very confirmation this enqueues. Keeping the id also keeps the panel URL valid.
"""

import uuid
from datetime import UTC, datetime
from typing import NamedTuple

from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.conversation import ConversationState
from app.models import Conversation
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import MessageRepository
from app.repositories.orders import OrderRepository
from app.repositories.outbox import OutboxRepository
from app.repositories.requests import RequestRepository
from app.repositories.turn_debug import TurnDebugRepository
from app.services.handoff import enqueue_reply

# Addressed to a tester, not a patient, but the agent speaks one language.
RESET_REPLY = "Listo, borré el contexto de esta conversación. Arrancamos de cero."


class ResetCounts(NamedTuple):
    """Rows removed per table — logged by the caller."""

    outbox: int
    labwin_writes: int
    requests: int
    orders: int
    turn_debug: int
    messages: int


async def reset_conversation(session: AsyncSession, conversation_id: uuid.UUID) -> ResetCounts:
    """Purge one conversation and queue the confirmation, in the caller's tx."""
    conversations = ConversationRepository(session)
    await conversations.acquire_lock(conversation_id)

    # Re-read inside this transaction. The caller reaches us after Tx1 has
    # committed, so its Conversation object is detached: with
    # expire_on_commit=False its attributes still read fine, but assigning to
    # them would persist nothing and the reset would silently no-op.
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None:  # pragma: no cover - created and locked by the caller
        raise LookupError(f"conversation {conversation_id} not found")

    # Before enqueue_reply, or the purge takes the confirmation with it.
    outbox_deleted = await OutboxRepository(session).delete_for_conversation(conversation_id)
    # requests.order_id → orders, so the request rows have to go before
    # OrderRepository drops the order (and its labwin_writes).
    requests_deleted = await RequestRepository(session).delete_for_conversation(conversation_id)
    writes_deleted, orders_deleted = await OrderRepository(session).delete_for_conversation(
        conversation_id
    )
    # turn_debug.inbound_message_id → messages, so these go before the log.
    debug_deleted = await TurnDebugRepository(session).delete_for_conversation(conversation_id)

    messages_deleted = await MessageRepository(session).delete_for_conversation(conversation_id)

    await conversations.set_state(conversation, ConversationState.INICIO.value)
    # set_state skips no-op transitions so the operator wait clock survives a
    # re-entry; a reset from INICIO still needs a fresh clock, so stamp it here.
    conversation.state_changed_at = datetime.now(UTC)
    # Takes the scratchpad (ADR 0032) with it: a tester resetting a flow must
    # not be answered from facts the previous run remembered.
    conversation.context = {}
    # Distinct from context["order_sede_id"] — both hold a chosen branch.
    conversation.sede_id = None

    await enqueue_reply(session, conversation, RESET_REPLY)

    return ResetCounts(
        outbox=outbox_deleted,
        labwin_writes=writes_deleted,
        requests=requests_deleted,
        orders=orders_deleted,
        turn_debug=debug_deleted,
        messages=messages_deleted,
    )
