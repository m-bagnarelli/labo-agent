"""Inbound message pipeline: dedupe → lock → persist → enqueue reply.

F0 behaviour: every inbound message gets one fixed reply. The FSM and the LLM
enter this pipeline in F1; the ordering guarantees established here (dedupe
first, advisory lock per conversation, outbox write in the same transaction as
the state change) are what later phases build on.
"""

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.providers.whatsapp import InboundMessage
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import MessageRepository
from app.repositories.outbox import OutboxRepository
from app.repositories.tenants import TenantRepository

log = structlog.get_logger(__name__)

# Patient-facing copy is rioplatense Spanish; everything else stays English.
PLACEHOLDER_REPLY = (
    "¡Hola! Recibimos tu mensaje. Todavía estamos poniendo a punto el servicio, "
    "así que en un ratito te contesta una persona del laboratorio. ¡Gracias por la paciencia!"
)

OUTBOX_TYPE_SEND_TEXT = "wa_send_text"


class InboundService:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]):
        self._sessionmaker = sessionmaker

    async def handle(self, message: InboundMessage) -> bool:
        """Process one inbound message. Returns True if it was accepted, False
        if it was a duplicate or could not be attributed to a tenant."""
        logger = log.bind(wa_message_id=message.wa_message_id, wa_phone=message.from_phone)

        async with self._sessionmaker() as session, session.begin():
            tenant = await TenantRepository(session).get_by_wa_phone_number_id(
                message.phone_number_id
            )
            if tenant is None:
                logger.warning("inbound.unknown_tenant", phone_number_id=message.phone_number_id)
                return False

            conversations = ConversationRepository(session)
            conversation = await conversations.get_or_create(tenant.id, message.from_phone)
            # Serialize concurrent work on this conversation (released at commit).
            await conversations.acquire_lock(conversation.id)
            logger = logger.bind(conversation_id=str(conversation.id))

            inserted = await MessageRepository(session).insert_inbound_deduped(
                conversation_id=conversation.id,
                wa_message_id=message.wa_message_id,
                type=message.type,
                content=message.text,
                media_ref=message.media_id,
            )
            if inserted is None:
                # Meta retried a webhook we already processed.
                logger.info("inbound.duplicate_ignored")
                return False

            await OutboxRepository(session).enqueue(
                OUTBOX_TYPE_SEND_TEXT,
                {
                    "conversation_id": str(conversation.id),
                    "to": message.from_phone,
                    "body": PLACEHOLDER_REPLY,
                },
            )
            logger.info("inbound.accepted", type=message.type)
            return True
