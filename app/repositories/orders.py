"""Order persistence.

Orders are the durable record of an interpreted photo. F3.1 moves the
extraction pipeline behind the durable outbox, so creating the order row must
be idempotent: a retry after a crash re-runs vision and must end up with the
same single `orders` row — keyed by the inbound `wa_message_id` that originated
it (CLAUDE.md §2.5). `create_or_reuse` is the frontier that guarantees that.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.order import OrderStatus
from app.models import Order


class OrderRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def create_or_reuse(
        self,
        conversation_id: uuid.UUID,
        wa_message_id: str,
        extraction: dict,
    ) -> Order:
        """Insert the order row for one photo, or return the existing row if a
        retry already created it. `extraction` is the raw vision output as it
        will be stored on a fresh insert; an existing row keeps its stored
        extraction (same photo, deterministic enough — never overwrite the
        audit trail with a re-read)."""
        stmt = (
            insert(Order)
            .values(
                conversation_id=conversation_id,
                wa_message_id=wa_message_id,
                extraction=extraction,
                status=OrderStatus.EXTRACTED.value,
            )
            .on_conflict_do_nothing(index_elements=["wa_message_id"])
            .returning(Order)
        )
        created = (await self._session.execute(stmt)).scalar_one_or_none()
        if created is not None:
            return created
        existing = await self._session.execute(
            select(Order).where(Order.wa_message_id == wa_message_id)
        )
        return existing.scalar_one()

    async def latest_for_conversation(self, conversation_id: uuid.UUID) -> Order | None:
        """The most recent order of a conversation. Used to attach validated
        data (gates) to an order that was already persisted by an earlier
        outcome — e.g. when the coverage settles on a later inbound message."""
        stmt = (
            select(Order)
            .where(Order.conversation_id == conversation_id)
            .order_by(Order.created_at.desc(), Order.id.desc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()
