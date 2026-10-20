"""Webhook ingest: persist the message and ask for a turn, in one transaction.

This is the only thing the WhatsApp webhook does per message (ADR 0061). It
never calls a model or decides anything. A crash after the commit loses
nothing: the message row and its pending `conversation_turn` are durable,
and the worker picks the turn up. A crash before it makes the webhook fail,
so Meta retries; the `wa_message_id` dedupe absorbs the retry.
"""

from datetime import UTC, datetime

import structlog
from sqlalchemy import func
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.conversation import CASE_IDLE, CASE_START_STATES, ConversationState
from app.providers.whatsapp import InboundMessage
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import MessageRepository
from app.repositories.outbox import OutboxRepository
from app.repositories.tenants import TenantRepository
from app.services.case_expiry import close_abandoned

log = structlog.get_logger(__name__)


class IngestService:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        *,
        debounce_seconds: float,
        max_wait_seconds: float,
    ):
        self._sessionmaker = sessionmaker
        self._debounce_seconds = debounce_seconds
        self._max_wait_seconds = max_wait_seconds

    async def accept(self, message: InboundMessage) -> bool:
        """Store one inbound message and schedule its conversation's turn.

        Returns False for a duplicate (Meta retry) or a number no tenant owns.
        Raises on database failure: the webhook must then answer non-200.
        """
        logger = log.bind(wa_message_id=message.wa_message_id)
        async with self._sessionmaker() as session, session.begin():
            served = await TenantRepository(session).get_number(message.phone_number_id)
            if served is None:
                logger.warning("ingest.unknown_tenant", phone_number_id=message.phone_number_id)
                return False
            number, tenant = served
            conversation = await ConversationRepository(session).get_or_create(
                tenant.id, number.id, message.from_phone
            )
            messages = MessageRepository(session)
            last_inbound = await messages.last_inbound_at(conversation.id)
            now = datetime.now(UTC)
            new_case = last_inbound is not None and now - last_inbound > CASE_IDLE
            if new_case:
                # Back after a day (ADR 0090). A request the bot still holds is
                # abandoned here too, in case the sweep has not run yet: the new
                # case must not resume it without its context.
                await ConversationRepository(session).acquire_lock(conversation.id)
                await session.refresh(conversation)
                await close_abandoned(session, conversation, now - CASE_IDLE)
            inserted = await messages.insert_inbound_deduped(
                conversation_id=conversation.id,
                wa_message_id=message.wa_message_id,
                type=message.type,
                content=message.text,
                media_ref=message.media_id,
                reply_to_wa_id=message.reply_to,
            )
            if inserted is None:
                logger.info("ingest.duplicate_ignored")
                return False
            if new_case and ConversationState(conversation.state) in CASE_START_STATES:
                # The agent and the dossier start from this message. `now()` is the
                # transaction's: the message's own timestamp. A person's case
                # (handed off, taken) carries on; so does one the system is on.
                conversation.case_started_at = func.now()
                if conversation.state == ConversationState.DONE.value:
                    # An earlier alta is history: the new case is general chat.
                    await ConversationRepository(session).set_state(
                        conversation, ConversationState.INICIO.value
                    )
                # Anything left unanswered from the old case stays history: it
                # is past the window, and the new turn must not answer it.
                stale = [m.id for m in await messages.unhandled_inbound(conversation.id)]
                await messages.mark_handled([i for i in stale if i != inserted])
                logger.info("ingest.case_started", conversation_id=str(conversation.id))
            await OutboxRepository(session).schedule_turn(
                conversation.id,
                tenant.slug,
                debounce_seconds=self._debounce_seconds,
                max_wait_seconds=self._max_wait_seconds,
            )
        logger.info(
            "ingest.accepted",
            conversation_id=str(conversation.id),
            type=message.type,
        )
        return True
