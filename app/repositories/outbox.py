"""Outbox queue persistence.

Enqueue happens inside the caller's transaction (same one as the state change
that originates the effect). Claiming uses FOR UPDATE SKIP LOCKED so several
workers never grab the same row.
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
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
                OutboxItem.next_retry_at <= datetime.now(UTC),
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
            item.next_retry_at = datetime.now(UTC) + timedelta(seconds=delay)
        await self._session.flush()

    async def delete_pending_sends(self, conversation_id: uuid.UUID) -> int:
        """Drop unsent ``wa_send_text`` rows for one conversation (ADR 0047).

        Used when an extraction or write outcome (or a derive) is about to
        enqueue the line the patient should see, so a Waiting bubble claimed
        earlier cannot land after it. Does not touch slow items or done rows.
        """
        stmt = (
            delete(OutboxItem)
            .where(
                OutboxItem.type == OUTBOX_TYPE_SEND_TEXT,
                OutboxItem.status == "pending",
                OutboxItem.payload["conversation_id"].astext == str(conversation_id),
            )
            .execution_options(synchronize_session=False)
        )
        return (await self._session.execute(stmt)).rowcount

    async def delete_for_conversation(self, conversation_id: uuid.UUID) -> int:
        """Drop every queued effect of one conversation (ADR 0016, dev reset).

        The queue has no conversation_id column — the link lives inside the
        JSONB payload, which all three item types carry. Deletes every status,
        not just pending: this is a purge, and a done row is history the reset
        is meant to erase. No index backs the payload predicate (only
        ix_outbox_pending exists), which is fine for a manual dev command.

        Rows already claimed by a running worker are locked FOR UPDATE, so this
        blocks until that transaction ends and then removes them.
        """
        stmt = (
            delete(OutboxItem)
            .where(OutboxItem.payload["conversation_id"].astext == str(conversation_id))
            # The reset runs in a fresh session holding no OutboxItem instances,
            # so there is nothing to synchronize — and the default "evaluate"
            # strategy cannot interpret a JSONB predicate in Python anyway.
            .execution_options(synchronize_session=False)
        )
        return (await self._session.execute(stmt)).rowcount
