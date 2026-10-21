"""Message log persistence. Append-only: content is never updated. The one
update is `mark_handled`, which stamps `handled_at` once when a turn has
consumed an inbound message (ADR 0061).

One deliberate exception to "no delete": `delete_for_conversation`, which only
the `/reset` dev command calls (ADR 0016). It is gated out of production and
wipes a whole conversation at once — never a single message. Nothing in the
patient-facing pipeline may delete from this table.
"""

import json
import uuid
from datetime import datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Message

# An outbound text WhatsApp never took (ADR 0093). Its `content` is JSON
# `{"text", "reason"}`: what was meant to go and why it did not, in the
# operator's words. Only `undelivered_parts` reads it.
UNDELIVERED_TYPE = "undelivered"


def undelivered_parts(content: str | None) -> tuple[str | None, str | None]:
    """(text, reason) of an `undelivered` row's content."""
    try:
        data = json.loads(content or "")
    except ValueError:
        return content, None
    if not isinstance(data, dict):
        return content, None
    return data.get("text"), data.get("reason")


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
        reply_to_wa_id: str | None = None,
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
                reply_to_wa_id=reply_to_wa_id,
            )
            .on_conflict_do_nothing(index_elements=["wa_message_id"])
            .returning(Message.id)
        )
        result = await self._session.execute(stmt)
        return result.scalar_one_or_none()

    async def last_inbound_at(self, conversation_id: uuid.UUID) -> datetime | None:
        """When the patient last wrote; None if they never did."""
        return (
            await self._session.execute(
                select(func.max(Message.created_at)).where(
                    Message.conversation_id == conversation_id, Message.direction == "in"
                )
            )
        ).scalar_one_or_none()

    async def unhandled_inbound(self, conversation_id: uuid.UUID) -> list[Message]:
        """Inbound messages no turn has consumed yet, oldest first.
        Served by ix_messages_unhandled_inbound."""
        stmt = (
            select(Message)
            .where(
                Message.conversation_id == conversation_id,
                Message.direction == "in",
                Message.handled_at.is_(None),
            )
            .order_by(Message.created_at, Message.id)
        )
        return list((await self._session.execute(stmt)).scalars())

    async def mark_handled(self, message_ids: list[uuid.UUID]) -> None:
        """Stamp `handled_at` on inbound messages a turn consumed. Idempotent."""
        if not message_ids:
            return
        stmt = (
            update(Message)
            .where(Message.id.in_(message_ids), Message.handled_at.is_(None))
            .values(handled_at=func.now())
            .execution_options(synchronize_session=False)
        )
        await self._session.execute(stmt)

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
        operator_id: uuid.UUID | None = None,
    ) -> Message:
        message = Message(
            conversation_id=conversation_id,
            wa_message_id=wa_message_id,
            direction="out",
            type=type,
            content=content,
            media_ref=media_ref,
            source=source,
            operator_id=operator_id,
        )
        self._session.add(message)
        await self._session.flush()
        return message

    async def append_undelivered(
        self,
        conversation_id: uuid.UUID,
        text: str,
        reason: str,
        source: str = "agent",
        operator_id: uuid.UUID | None = None,
    ) -> Message:
        """Log an outbound text that died in the queue (ADR 0093), so the
        operator sees in the thread what did not reach the patient and why."""
        return await self.append_outbound(
            conversation_id=conversation_id,
            type=UNDELIVERED_TYPE,
            content=json.dumps({"text": text, "reason": reason}, ensure_ascii=False),
            source=source,
            operator_id=operator_id,
        )

    async def delete_for_conversation(self, conversation_id: uuid.UUID) -> int:
        """Wipe the message log of one conversation (ADR 0016, dev reset only —
        see the module docstring).

        This drops the wa_message_id dedupe rows too, so a Meta webhook retry of
        any purged inbound is accepted again. That is acceptable for the reset
        command (re-running it is idempotent) and is the reason nothing else may
        call this.

        Bucket objects are orphaned by this: media keys are derived from
        wa_message_id (ADR 0009), which this erases.
        """
        stmt = (
            delete(Message)
            .where(Message.conversation_id == conversation_id)
            # Fresh session, no Message instances loaded — nothing to sync.
            .execution_options(synchronize_session=False)
        )
        return (await self._session.execute(stmt)).rowcount
