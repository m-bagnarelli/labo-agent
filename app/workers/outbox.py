"""Outbox consumer: drains queued effects, one handler per item type.

Claim, execute and mark happen inside a single transaction, so a crash mid-way
leaves the row locked-then-released as pending and it is retried — at-least-once
delivery. Handlers must therefore be safe to re-run, or guarded upstream (the
LabWin POST handler in F3 verifies existence before retrying).
"""

import asyncio
import uuid

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.providers.whatsapp import WhatsAppError, WhatsAppProvider
from app.repositories.messages import MessageRepository
from app.repositories.outbox import OUTBOX_TYPE_SEND_TEXT, OutboxRepository

log = structlog.get_logger(__name__)


class OutboxWorker:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        settings: Settings,
        whatsapp: WhatsAppProvider,
    ):
        self._sessionmaker = sessionmaker
        self._settings = settings
        self._whatsapp = whatsapp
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
        async with self._sessionmaker() as session, session.begin():
            repo = OutboxRepository(session)
            items = await repo.claim_due(limit=batch_size)
            for item in items:
                logger = log.bind(outbox_id=item.id, type=item.type)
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
            return len(items)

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
