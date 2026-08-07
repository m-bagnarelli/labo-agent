"""Message log persistence. Append-only: no update/delete methods on purpose."""

import uuid

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Message


class MessageRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def insert_inbound_deduped(
        self,
        conversation_id: uuid.UUID,
        wa_message_id: str,
        type: str,
        content: str | None,
        media_ref: str | None = None,
    ) -> uuid.UUID | None:
        """Insert an inbound message; returns None if wa_message_id was already
        seen (Meta webhook retry) — the dedupe gate of the whole pipeline."""
        stmt = (
            insert(Message)
            .values(
                id=uuid.uuid4(),
                conversation_id=conversation_id,
                wa_message_id=wa_message_id,
                direction="in",
                type=type,
                content=content,
                media_ref=media_ref,
            )
            .on_conflict_do_nothing(index_elements=["wa_message_id"])
            .returning(Message.id)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def append_outbound(
        self,
        conversation_id: uuid.UUID,
        type: str,
        content: str | None,
        wa_message_id: str | None = None,
        media_ref: str | None = None,
    ) -> Message:
        message = Message(
            conversation_id=conversation_id,
            wa_message_id=wa_message_id,
            direction="out",
            type=type,
            content=content,
            media_ref=media_ref,
        )
        self._session.add(message)
        await self._session.flush()
        return message
