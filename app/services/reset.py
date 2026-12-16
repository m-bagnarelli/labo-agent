"""Conversation reset — the `/reset` dev command (ADR 0016, 0046).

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
outbox → case_resolutions → agenda_bookings → labwin_export_items → labwin_writes →
requests → orders →
turn_debug → messages → conversation update.

The `conversations` row itself is updated in place, not deleted: the outbox
worker still has FKs onto it, and keeping the id keeps the panel URL valid.
`agent_reports` survive the reset on purpose (ADR 0086): each holds its own
snapshot and points only at the conversation row, which stays; a pending
Slack delivery is keyed by report, not conversation, so the outbox purge
leaves it.
Ack is a WhatsApp reaction on the `/reset` message (ADR 0046), not an outbound
text, so this function does not enqueue a reply.
"""

import uuid
from datetime import UTC, datetime
from typing import NamedTuple

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.conversation import ConversationState
from app.models import Conversation, LabwinExportItem, Order
from app.repositories.agendas import AgendaRepository
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import MessageRepository
from app.repositories.orders import OrderRepository
from app.repositories.outbox import OutboxRepository
from app.repositories.requests import RequestRepository
from app.repositories.resolutions import ResolutionRepository
from app.repositories.turn_debug import TurnDebugRepository

RESET_ACK_EMOJI = "👍"


class ResetCounts(NamedTuple):
    """Rows removed per table — logged by the caller."""

    outbox: int
    case_resolutions: int
    agenda_bookings: int
    labwin_writes: int
    requests: int
    orders: int
    turn_debug: int
    messages: int


async def reset_conversation(session: AsyncSession, conversation_id: uuid.UUID) -> ResetCounts:
    """Purge one conversation in the caller's tx. No outbound text."""
    conversations = ConversationRepository(session)
    await conversations.acquire_lock(conversation_id)

    # Re-read inside this transaction. The caller reaches us after Tx1 has
    # committed, so its Conversation object is detached: with
    # expire_on_commit=False its attributes still read fine, but assigning to
    # them would persist nothing and the reset would silently no-op.
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None:  # pragma: no cover - created and locked by the caller
        raise LookupError(f"conversation {conversation_id} not found")

    outbox_deleted = await OutboxRepository(session).delete_for_conversation(conversation_id)
    # case_resolutions → requests / orders, so they go first.
    resolutions_deleted = await ResolutionRepository(session).delete_for_conversation(
        conversation_id
    )
    # agenda_bookings.request_id → requests (ADR 0107).
    bookings_deleted = await AgendaRepository(session).delete_for_conversation(conversation_id)
    # labwin_export_items → requests / orders (ADR 0109): a queued order leaves
    # the TXT queue with the conversation. An already exported one leaves its
    # file's record too (dev reset only).
    await session.execute(
        delete(LabwinExportItem)
        .where(
            LabwinExportItem.order_id.in_(
                select(Order.id).where(Order.conversation_id == conversation_id)
            )
        )
        .execution_options(synchronize_session=False)
    )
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
    # First contact again: a new case from here (ADR 0090).
    conversation.case_started_at = conversation.state_changed_at
    # `context` is empty since ADR 0061 (facts live in `requests`); cleared
    # anyway so a legacy row never answers a tester from a previous run.
    conversation.context = {}
    # Distinct from context["order_sede_id"] — both hold a chosen branch.
    conversation.sede_id = None

    return ResetCounts(
        outbox=outbox_deleted,
        case_resolutions=resolutions_deleted,
        agenda_bookings=bookings_deleted,
        labwin_writes=writes_deleted,
        requests=requests_deleted,
        orders=orders_deleted,
        turn_debug=debug_deleted,
        messages=messages_deleted,
    )
