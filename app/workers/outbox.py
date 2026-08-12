"""Outbox consumer: drains queued effects, one handler per item type.

Most effects are fast and are claimed, executed and marked inside a single
transaction — a crash mid-way leaves the row pending and it is retried, so
handlers must be safe to re-run or guarded upstream (the LabWin POST handler
in F3 verifies existence before retrying).

`order_extract` is different (F3.1): its handler runs the extraction pipeline
(download → bucket → vision, seconds of model latency), which must not happen
inside the claim transaction — ADR 0005 applies here as much as it does to the
inbound pipeline, and holding a lock or a pooled connection across vision
would serialize the queue. So slow items are claimed in the transaction (kept
out of other workers' hands for the run), released, and processed *outside*
it; their outcome commits atomically in a later transaction that also marks
the item done. A crash before that transaction leaves the item pending and a
retry redoes the pipeline idempotently (orders are keyed by `wa_message_id`).
"""

import asyncio
import uuid

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.models import OutboxItem
from app.providers.whatsapp import WhatsAppError, WhatsAppProvider
from app.repositories.messages import MessageRepository
from app.repositories.outbox import (
    OUTBOX_TYPE_LABWIN_CREATE,
    OUTBOX_TYPE_ORDER_EXTRACT,
    OUTBOX_TYPE_SEND_TEXT,
    OutboxRepository,
)

log = structlog.get_logger(__name__)


class OutboxWorker:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        settings: Settings,
        whatsapp: WhatsAppProvider,
        inbound=None,
    ):
        self._sessionmaker = sessionmaker
        self._settings = settings
        self._whatsapp = whatsapp
        self._inbound = inbound
        self._stopping = asyncio.Event()

    async def run_forever(self) -> None:
        """Poll until stop() is called."""
        log.info("outbox.worker_started", interval=self._settings.outbox_poll_interval_seconds)
        while not self._stopping.is_set():
            try:
                processed = await self.run_once()
            except Exception:  # a worker must never die on one bad batch
                log.exception("outbox.batch_failed")
                processed = 0
            if processed == 0:
                try:
                    await asyncio.wait_for(
                        self._stopping.wait(), timeout=self._settings.outbox_poll_interval_seconds
                    )
                except TimeoutError:
                    pass

    def stop(self) -> None:
        self._stopping.set()

    async def run_once(self, batch_size: int = 10) -> int:
        """Process one batch. Returns how many items were claimed."""
        slow: list[OutboxItem] = []
        async with self._sessionmaker() as session, session.begin():
            repo = OutboxRepository(session)
            items = await repo.claim_due(limit=batch_size)
            for item in items:
                logger = log.bind(outbox_id=item.id, type=item.type)
                if item.type in (OUTBOX_TYPE_ORDER_EXTRACT, OUTBOX_TYPE_LABWIN_CREATE):
                    # Slow effect: claim now (so the same run owns it) and
                    # process after this transaction commits — the pipeline
                    # must not hold a connection (ADR 0005).
                    slow.append(item)
                    continue
                try:
                    await self._dispatch(session, item.type, item.payload)
                except WhatsAppError as exc:
                    logger.warning("outbox.item_failed", error=str(exc), retryable=exc.retryable)
                    await repo.mark_failed_attempt(
                        item,
                        str(exc),
                        max_attempts=self._settings.outbox_max_attempts if exc.retryable else 1,
                    )
                except Exception as exc:
                    logger.exception("outbox.item_error")
                    await repo.mark_failed_attempt(
                        item, str(exc), max_attempts=self._settings.outbox_max_attempts
                    )
                else:
                    await repo.mark_done(item)
                    logger.info("outbox.item_done")
        for item in slow:
            await self._run_slow_item(item)
        return len(items)

    async def _run_slow_item(self, item: OutboxItem) -> None:
        """Process one slow item outside any transaction; the outcome (order
        row + transition + reply + audit + mark done) commits atomically inside
        the inbound handler. Any unexpected error dead-letters the item after
        the configured attempts."""
        logger = log.bind(outbox_id=item.id, type=item.type)
        try:
            if self._inbound is None:
                raise RuntimeError("inbound service not configured for slow items")
            if item.type == OUTBOX_TYPE_ORDER_EXTRACT:
                await self._inbound.process_order_extraction(
                    item.payload, outbox_item_id=item.id
                )
            elif item.type == OUTBOX_TYPE_LABWIN_CREATE:
                await self._inbound.process_labwin_create(
                    item.payload,
                    outbox_item_id=item.id,
                    dry_run=self._settings.dry_run,
                    attempts=item.attempts,
                    max_attempts=self._settings.outbox_max_attempts,
                )
            else:  # pragma: no cover - dispatch is symmetric with run_once
                raise ValueError(f"unhandled slow item type: {item.type}")
        except Exception as exc:
            logger.exception("outbox.slow_item_failed", error=str(exc))
            async with self._sessionmaker() as session, session.begin():
                fresh = await session.get(OutboxItem, item.id)
                if fresh is not None:
                    await OutboxRepository(session).mark_failed_attempt(
                        fresh, str(exc), max_attempts=self._settings.outbox_max_attempts
                    )

    async def _dispatch(self, session: AsyncSession, type: str, payload: dict) -> None:
        if type == OUTBOX_TYPE_SEND_TEXT:
            await self._send_text(session, payload)
            return
        raise ValueError(f"unknown outbox item type: {type}")

    async def _send_text(self, session: AsyncSession, payload: dict) -> None:
        wa_message_id = await self._whatsapp.send_text(payload["to"], payload["body"])
        await MessageRepository(session).append_outbound(
            conversation_id=uuid.UUID(payload["conversation_id"]),
            type="text",
            content=payload["body"],
            wa_message_id=wa_message_id or None,
            # Old pending items predate the source field: all of them were agent writes.
            source=payload.get("source", "agent"),
        )
