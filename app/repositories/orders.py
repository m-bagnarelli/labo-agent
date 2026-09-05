"""Order persistence.

Orders are the durable record of an interpreted photo. F3.1 moves the
extraction pipeline behind the durable outbox, so creating the order row must
be idempotent: a retry after a crash re-runs vision and must end up with the
same single `orders` row — keyed by the inbound `wa_message_id` that originated
it (AGENTS.md principle 5). `create_or_reuse` is the frontier that guarantees that.
"""

import uuid

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.order import OrderStatus
from app.models import LabwinWrite, Order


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

    async def delete_for_conversation(self, conversation_id: uuid.UUID) -> tuple[int, int]:
        """Drop the orders of one conversation and their LabWin audit rows
        (ADR 0016, dev reset). Returns (labwin_writes deleted, orders deleted).

        The audit rows go first: labwin_writes.order_id has no ON DELETE
        CASCADE (no FK in this schema does), so deleting orders first fails.
        They live here rather than in their own repository because they are
        only ever written inline by the inbound write outcome — orders owns
        that subtree.

        Callers that also purge `messages` MUST call this: orders.wa_message_id
        and messages.wa_message_id are two independent UNIQUE keys over the same
        value, so keeping orders while dropping messages makes a re-sent photo
        pass the inbound dedupe and then get the stale extraction back from
        create_or_reuse.
        """
        # synchronize_session=False: the reset runs in a fresh session holding
        # no instances of either model, and "evaluate" cannot interpret the
        # subquery in Python.
        writes = await self._session.execute(
            delete(LabwinWrite)
            .where(
                LabwinWrite.order_id.in_(
                    select(Order.id).where(Order.conversation_id == conversation_id)
                )
            )
            .execution_options(synchronize_session=False)
        )
        orders = await self._session.execute(
            delete(Order)
            .where(Order.conversation_id == conversation_id)
            .execution_options(synchronize_session=False)
        )
        return writes.rowcount, orders.rowcount
