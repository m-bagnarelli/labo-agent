"""Message log persistence. Append-only: no update/delete methods on purpose."""

import uuid

from sqlalchemy import select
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

    async def recent_history(
        self,
        conversation_id: uuid.UUID,
        limit: int = 20,
        exclude_message_id: uuid.UUID | None = None,
    ) -> list[dict]:
        """Last `limit` text messages in chronological order, shaped for the
        LLM: [{"role": "user"|"assistant", "content": str}]. The message being
        processed right now is excluded (the provider appends it itself).
        Served by ix_messages_conversation_created."""
        stmt = (
            select(Message)
            .where(
                Message.conversation_id == conversation_id,
                Message.type == "text",
                Message.content.is_not(None),
            )
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(limit)
        )
        if exclude_message_id is not None:
            stmt = stmt.where(Message.id != exclude_message_id)
        rows = list((await self._session.execute(stmt)).scalars())
        rows.reverse()
        return [
            {"role": "user" if m.direction == "in" else "assistant", "content": m.content}
            for m in rows
        ]

    async def list_for_conversation(self, conversation_id: uuid.UUID) -> list[Message]:
        """Full chronological history for the admin panel — every message
        type, unlike recent_history() which is scoped to the LLM's context."""
        stmt = (
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at, Message.id)
        )
        return list((await self._session.execute(stmt)).scalars())

    async def append_outbound(
        self,
        conversation_id: uuid.UUID,
        type: str,
        content: str | None,
        wa_message_id: str | None = None,
        media_ref: str | None = None,
        source: str | None = "agent",
    ) -> Message:
        message = Message(
            conversation_id=conversation_id,
            wa_message_id=wa_message_id,
            direction="out",
            type=type,
            content=content,
            media_ref=media_ref,
            source=source,
        )
        self._session.add(message)
        await self._session.flush()
        return message
