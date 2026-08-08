"""Conversation persistence. State transition *rules* live in
app.domain.conversation; services enforce them — this repository only persists.
"""

import uuid
from datetime import datetime

from sqlalchemy import select, true
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Conversation, Message


class ConversationRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def get_or_create(self, tenant_id: uuid.UUID, wa_phone: str) -> Conversation:
        """Concurrency-safe upsert on (tenant_id, wa_phone)."""
        stmt = (
            insert(Conversation)
            .values(id=uuid.uuid4(), tenant_id=tenant_id, wa_phone=wa_phone, context={})
            .on_conflict_do_nothing(index_elements=["tenant_id", "wa_phone"])
        )
        await self._session.execute(stmt)
        result = await self._session.execute(
            select(Conversation).where(
                Conversation.tenant_id == tenant_id, Conversation.wa_phone == wa_phone
            )
        )
        return result.scalar_one()

    async def list_with_last_message(
        self, state: str | None, limit: int, offset: int
    ) -> list[tuple[Conversation, str | None, datetime | None]]:
        """Admin panel's main table: conversations newest-activity-first, each
        paired with its most recent message (any type) via a LATERAL join —
        one query instead of N+1. `state` filters by exact FSM state."""
        last_message = (
            select(Message.content, Message.created_at)
            .where(Message.conversation_id == Conversation.id)
            .order_by(Message.created_at.desc())
            .limit(1)
            .lateral()
        )
        stmt = (
            select(Conversation, last_message.c.content, last_message.c.created_at)
            .outerjoin(last_message, true())
            .order_by(Conversation.updated_at.desc())
            .limit(limit)
            .offset(offset)
        )
        if state:
            stmt = stmt.where(Conversation.state == state)
        result = await self._session.execute(stmt)
        return [tuple(row) for row in result.all()]

    async def set_state(self, conversation: Conversation, state: str) -> None:
        conversation.state = state
        await self._session.flush()

    async def acquire_lock(self, conversation_id: uuid.UUID) -> None:
        """Transaction-scoped advisory lock serializing work per conversation.
        Released automatically at commit/rollback."""
        from sqlalchemy import func, select as sa_select

        # Advisory locks take bigints; derive a stable 64-bit key from the UUID.
        key = int.from_bytes(conversation_id.bytes[:8], "big", signed=True)
        await self._session.execute(sa_select(func.pg_advisory_xact_lock(key)))
