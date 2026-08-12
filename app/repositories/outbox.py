"""Outbox queue persistence.

Enqueue happens inside the caller's transaction (same one as the state change
that originates the effect). Claiming uses FOR UPDATE SKIP LOCKED so several
workers never grab the same row.
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import OutboxItem

# Queue vocabulary lives next to the queue: enqueuers (inbound, handoff, admin)
# and the worker all import it from here.
OUTBOX_TYPE_SEND_TEXT = "wa_send_text"
# Slow effect (F3.1): download → bucket → vision → route. Runs outside the
# claim transaction (ADR 0005); the outcome applies atomically in the worker.
OUTBOX_TYPE_ORDER_EXTRACT = "order_extract"
# Slow effect (F3.3): the confirmed order intake → POST /Pacientes → outcome.
# Same durability shape as order_extract: runs outside the claim transaction
# and the audit + reply commit atomically.
OUTBOX_TYPE_LABWIN_CREATE = "labwin_create_order"


class OutboxRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def enqueue(self, type: str, payload: dict) -> OutboxItem:
        item = OutboxItem(type=type, payload=payload)
        self._session.add(item)
        await self._session.flush()
        return item

    async def claim_due(self, limit: int = 10) -> list[OutboxItem]:
        """Lock and return due pending items. Rows stay locked until the
        caller's transaction ends, so process-and-mark must happen within it."""
        stmt = (
            select(OutboxItem)
            .where(
                OutboxItem.status == "pending",
                OutboxItem.next_retry_at <= datetime.now(timezone.utc),
            )
            .order_by(OutboxItem.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars())

    async def mark_done(self, item: OutboxItem) -> None:
        item.status = "done"
        await self._session.flush()

    async def mark_failed_attempt(
        self, item: OutboxItem, error: str, max_attempts: int, base_backoff_seconds: float = 5.0
    ) -> None:
        """Record a failed attempt: exponential backoff, dead-letter after
        max_attempts."""
        item.attempts += 1
        item.last_error = error
        if item.attempts >= max_attempts:
            item.status = "failed"
        else:
            delay = base_backoff_seconds * (2 ** (item.attempts - 1))
            item.next_retry_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
        await self._session.flush()
