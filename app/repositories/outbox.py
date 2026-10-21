"""Outbox queue persistence.

Enqueue happens inside the caller's transaction (same one as the state change
that originates the effect). Claiming uses FOR UPDATE SKIP LOCKED and then
holds a lease: the row moves to `processing` with `locked_until`, the claim
commits, and the effect runs outside any transaction. An expired lease makes
the row claimable again, so a crashed worker's items are picked up by the
next one (ADR 0061).

Per-conversation order: for `SERIAL_TYPES` only the oldest open item of that
type in a conversation is claimable. Bubbles go out in the order they were
enqueued, and a conversation never runs two turns at once. A delayed bubble
therefore holds the ones after it until it is sent or cancelled
(`cancel_pending_notice`).
"""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, delete, exists, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models import OutboxItem

# Queue vocabulary lives next to the queue: enqueuers (ingest, inbound,
# handoff, admin) and the worker all import it from here.
OUTBOX_TYPE_SEND_TEXT = "wa_send_text"
# One patient turn: every unhandled inbound message of the conversation.
# At most one pending per conversation; a burst pushes its due time (ADR 0061).
OUTBOX_TYPE_CONVERSATION_TURN = "conversation_turn"
# Download → bucket → vision → outcome.
OUTBOX_TYPE_ORDER_EXTRACT = "order_extract"
# The confirmed order intake → POST /Pacientes → outcome.
OUTBOX_TYPE_LABWIN_CREATE = "labwin_create_order"
# An operator's report of the agent → Slack (ADR 0086). Keyed by report_id,
# never conversation_id, so `/reset` does not purge a pending report.
OUTBOX_TYPE_SLACK_REPORT = "slack_report"
# A failure alert for the developers (ADR 0095). Never bound to a
# conversation (`conversation` in the payload, not `conversation_id`), so
# `/reset` leaves it and it is never serial.
OUTBOX_TYPE_SLACK_ALERT = "slack_alert"

STATUS_PENDING = "pending"
STATUS_PROCESSING = "processing"
STATUS_DONE = "done"
STATUS_FAILED = "failed"

# Types that must run one at a time, in order, per conversation.
SERIAL_TYPES = (OUTBOX_TYPE_SEND_TEXT, OUTBOX_TYPE_CONVERSATION_TURN)


class OutboxRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def enqueue(self, type: str, payload: dict, delay_seconds: float = 0) -> OutboxItem:
        raw_conversation = payload.get("conversation_id")
        conversation_id = uuid.UUID(str(raw_conversation)) if raw_conversation else None
        item = OutboxItem(type=type, payload=payload, conversation_id=conversation_id)
        if delay_seconds:
            item.next_retry_at = func.now() + timedelta(seconds=delay_seconds)
        self._session.add(item)
        await self._session.flush()
        return item

    async def schedule_turn(
        self,
        conversation_id: uuid.UUID,
        tenant_slug: str,
        *,
        debounce_seconds: float,
        max_wait_seconds: float,
    ) -> None:
        """Ask for a turn of this conversation, coalescing bursts.

        The first message creates the pending turn due in `debounce_seconds`.
        Each further message pushes it again, but never past
        `max_wait_seconds` after the first one — a patient typing for a
        minute still gets an answer.
        """
        debounce = timedelta(seconds=debounce_seconds)
        stmt = (
            insert(OutboxItem)
            .values(
                type=OUTBOX_TYPE_CONVERSATION_TURN,
                conversation_id=conversation_id,
                payload={"conversation_id": str(conversation_id), "tenant_slug": tenant_slug},
                status=STATUS_PENDING,
                next_retry_at=func.now() + debounce,
            )
            .on_conflict_do_update(
                index_elements=["conversation_id"],
                index_where=text("type = 'conversation_turn' AND status = 'pending'"),
                set_={
                    "next_retry_at": func.least(
                        func.now() + debounce,
                        OutboxItem.__table__.c.created_at + timedelta(seconds=max_wait_seconds),
                    )
                },
            )
        )
        await self._session.execute(stmt)

    async def cancel_pending_notice(self, conversation_id: uuid.UUID, notice: str) -> int:
        """Drop a delayed notice that has not gone out yet (still pending, so
        not claimed). Once claimed it is sent, and what follows waits for it."""
        result = await self._session.execute(
            delete(OutboxItem).where(
                OutboxItem.conversation_id == conversation_id,
                OutboxItem.type == OUTBOX_TYPE_SEND_TEXT,
                OutboxItem.status == STATUS_PENDING,
                OutboxItem.payload["notice"].astext == notice,
            )
        )
        return result.rowcount or 0

    async def claim_due(self, limit: int, lease_seconds: float) -> list[OutboxItem]:
        """Lease up to `limit` due items and return them.

        Due means pending with `next_retry_at` reached, or processing with an
        expired lease. The caller commits right after; the rows stay
        `processing` until `mark_done` / `mark_failed_attempt`.
        """
        now = datetime.now(UTC)
        item = OutboxItem
        earlier = aliased(OutboxItem)
        head_of_line = ~exists().where(
            earlier.conversation_id == item.conversation_id,
            earlier.type == item.type,
            earlier.status.in_((STATUS_PENDING, STATUS_PROCESSING)),
            earlier.id < item.id,
        )
        due = or_(
            and_(item.status == STATUS_PENDING, item.next_retry_at <= now),
            and_(item.status == STATUS_PROCESSING, item.locked_until < now),
        )
        serial_ok = or_(
            item.type.not_in(SERIAL_TYPES),
            item.conversation_id.is_(None),
            head_of_line,
        )
        stmt = (
            select(item)
            .where(due, serial_ok)
            .order_by(item.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        items = list((await self._session.execute(stmt)).scalars())
        locked_until = now + timedelta(seconds=lease_seconds)
        for claimed in items:
            claimed.status = STATUS_PROCESSING
            claimed.locked_until = locked_until
        await self._session.flush()
        return items

    async def mark_done(self, item: OutboxItem) -> None:
        item.status = STATUS_DONE
        item.locked_until = None
        await self._session.flush()

    async def mark_failed_attempt(
        self, item: OutboxItem, error: str, max_attempts: int, base_backoff_seconds: float = 5.0
    ) -> bool:
        """Record a failed attempt: back to pending with exponential backoff,
        dead-letter after max_attempts. Returns True when dead-lettered.

        A failed turn whose conversation already has a newer pending turn is
        folded into it (the partial unique index allows one pending turn):
        the pending row inherits the attempt count and the backoff, so a
        model that keeps failing while the patient keeps typing still reaches
        its last attempt.
        """
        item.attempts += 1
        item.last_error = error
        item.locked_until = None
        dead = item.attempts >= max_attempts
        delay = timedelta(seconds=base_backoff_seconds * (2 ** (item.attempts - 1)))
        if not dead and item.type == OUTBOX_TYPE_CONVERSATION_TURN:
            newer = await self._pending_turn(item.conversation_id, exclude_id=item.id)
            if newer is not None:
                newer.attempts = max(newer.attempts, item.attempts)
                newer.last_error = error
                newer.next_retry_at = max(newer.next_retry_at, datetime.now(UTC) + delay)
                item.status = STATUS_DONE
                item.last_error = f"folded into {newer.id}: {error}"
                await self._session.flush()
                return False
        if dead:
            item.status = STATUS_FAILED
        else:
            item.status = STATUS_PENDING
            item.next_retry_at = datetime.now(UTC) + delay
        await self._session.flush()
        return dead

    async def requeue(self, item: OutboxItem, reason: str) -> None:
        """Back to pending, due now, without counting an attempt: the run was
        not a failure (a turn that found its conversation moved, `StaleTurn`).

        Like a failed turn, it folds into a newer pending turn of the same
        conversation when there is one: that turn reads every unhandled
        message anyway, and keeps the higher attempt count.
        """
        item.last_error = reason
        item.locked_until = None
        if item.type == OUTBOX_TYPE_CONVERSATION_TURN:
            newer = await self._pending_turn(item.conversation_id, exclude_id=item.id)
            if newer is not None:
                newer.attempts = max(newer.attempts, item.attempts)
                item.status = STATUS_DONE
                item.last_error = f"folded into {newer.id}: {reason}"
                await self._session.flush()
                return
        item.status = STATUS_PENDING
        item.next_retry_at = datetime.now(UTC)
        await self._session.flush()

    async def _pending_turn(
        self, conversation_id: uuid.UUID | None, *, exclude_id: int
    ) -> OutboxItem | None:
        if conversation_id is None:
            return None
        stmt = (
            select(OutboxItem)
            .where(
                OutboxItem.type == OUTBOX_TYPE_CONVERSATION_TURN,
                OutboxItem.status == STATUS_PENDING,
                OutboxItem.conversation_id == conversation_id,
                OutboxItem.id != exclude_id,
            )
            .with_for_update()
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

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
                OutboxItem.status == STATUS_PENDING,
                OutboxItem.conversation_id == conversation_id,
            )
            .execution_options(synchronize_session=False)
        )
        return (await self._session.execute(stmt)).rowcount

    async def delete_for_conversation(self, conversation_id: uuid.UUID) -> int:
        """Drop every queued effect of one conversation (ADR 0016, dev reset).

        Deletes every status, not just pending: this is a purge, and a done
        row is history the reset is meant to erase.
        """
        stmt = (
            delete(OutboxItem)
            .where(OutboxItem.conversation_id == conversation_id)
            # The reset runs in a fresh session holding no OutboxItem instances.
            .execution_options(synchronize_session=False)
        )
        return (await self._session.execute(stmt)).rowcount
