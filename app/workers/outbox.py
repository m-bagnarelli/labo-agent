"""Outbox consumer: leases due items and runs them concurrently (ADR 0061).

Each poll claims up to the free concurrency slots in one short transaction
(`OutboxRepository.claim_due`: `processing` + `locked_until`) and commits.
Every item then runs as its own task, outside any transaction — no effect
holds a lock or a pooled connection while it waits on Meta, the model or
LabWin (ADR 0005). The outcome is recorded in a fresh transaction: done, or
back to pending with backoff, or dead-lettered after `outbox_max_attempts`.
A turn that found its conversation moved (`StaleTurn`) is not a failure: it
goes back to pending at once and its attempts stay as they were.

Delivery is at-least-once. A worker that dies mid-item leaves the lease to
expire and the next claim runs the item again, so handlers must be safe to
re-run: turns only consume unhandled messages, extraction is keyed by
`wa_message_id`, and a LabWin retry verifies before creating (ADR 0018).

Ordering: sends and turns are claimed head-of-line per conversation, so two
bubbles never race and a conversation never runs two turns at once.
"""

import asyncio
import uuid

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.models import OutboxItem
from app.providers.slack import SlackError, SlackNotifier
from app.providers.whatsapp import WhatsAppError, WhatsAppProvider
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import MessageRepository
from app.repositories.outbox import (
    OUTBOX_TYPE_CONVERSATION_TURN,
    OUTBOX_TYPE_LABWIN_CREATE,
    OUTBOX_TYPE_ORDER_EXTRACT,
    OUTBOX_TYPE_SEND_TEXT,
    OUTBOX_TYPE_SLACK_ALERT,
    OUTBOX_TYPE_SLACK_REPORT,
    STATUS_DONE,
    STATUS_PROCESSING,
    OutboxRepository,
)
from app.services import agent_reports, alerts, handoff
from app.services.alerts import Alerts
from app.services.desk import choices as options
from app.services.desk.engine import StaleTurn

log = structlog.get_logger(__name__)

# Effects whose permanent failure would otherwise leave the patient waiting.
# Team notifications (Slack) are never here: a dead post derives no one. A
# dead text has its own path (`_record_undelivered`, ADR 0093).
_GIVE_UP_TYPES = frozenset(
    {OUTBOX_TYPE_CONVERSATION_TURN, OUTBOX_TYPE_ORDER_EXTRACT, OUTBOX_TYPE_LABWIN_CREATE}
)


class OutboxWorker:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        settings: Settings,
        whatsapp: WhatsAppProvider,
        desk=None,
        slack: SlackNotifier | None = None,
        alerts: Alerts | None = None,
    ):
        self._sessionmaker = sessionmaker
        self._settings = settings
        self._whatsapp = whatsapp
        self._desk = desk
        self._slack = slack or SlackNotifier(settings)
        self._alerts = alerts or Alerts(settings)
        self._stopping = asyncio.Event()
        self._running: set[asyncio.Task] = set()

    async def run_forever(self) -> None:
        """Poll until stop() is called, keeping up to `outbox_concurrency`
        items in flight."""
        log.info(
            "outbox.worker_started",
            interval=self._settings.outbox_poll_interval_seconds,
            concurrency=self._settings.outbox_concurrency,
        )
        try:
            while not self._stopping.is_set():
                free = self._settings.outbox_concurrency - len(self._running)
                claimed = 0
                if free > 0:
                    try:
                        claimed = await self._claim_and_start(free)
                    except Exception:  # a worker must never die on one bad poll
                        log.exception("outbox.claim_failed")
                if claimed == 0 or free <= claimed:
                    await self._idle()
        finally:
            for task in list(self._running):
                task.cancel()
            await asyncio.gather(*self._running, return_exceptions=True)

    def stop(self) -> None:
        self._stopping.set()

    async def _idle(self) -> None:
        """Wait for the poll interval, a finished item, or stop."""
        waiters = [asyncio.create_task(self._stopping.wait())]
        waiters.extend(self._running)
        done, _ = await asyncio.wait(
            waiters,
            timeout=self._settings.outbox_poll_interval_seconds,
            return_when=asyncio.FIRST_COMPLETED,
        )
        if waiters[0] not in done:
            waiters[0].cancel()

    async def _claim_and_start(self, limit: int) -> int:
        async with self._sessionmaker() as session, session.begin():
            items = await OutboxRepository(session).claim_due(
                limit=limit, lease_seconds=self._settings.outbox_lease_seconds
            )
            claimed = [(item.id, item.type, dict(item.payload), item.attempts) for item in items]
        for item_id, item_type, payload, attempts in claimed:
            task = asyncio.create_task(self._run(item_id, item_type, payload, attempts))
            self._running.add(task)
            task.add_done_callback(self._running.discard)
        return len(claimed)

    async def _run(self, item_id: int, item_type: str, payload: dict, attempts: int) -> None:
        """Execute one leased item and record the outcome.

        Every log line of the item, the providers' included, carries its
        conversation_id: they log that, never the patient's phone (ADR 0092).
        Each item runs in its own task, so the binding stays with it."""
        conversation_id = payload.get("conversation_id")
        context = {"conversation_id": conversation_id} if conversation_id else {}
        with structlog.contextvars.bound_contextvars(**context):
            logger = log.bind(outbox_id=item_id, type=item_type)
            try:
                await self._execute(item_id, item_type, payload, attempts)
            except StaleTurn as exc:
                logger.info("outbox.item_stale", error=str(exc))
                await self._requeue(item_id, str(exc))
            except (WhatsAppError, SlackError) as exc:
                logger.warning("outbox.item_failed", error=str(exc), retryable=exc.retryable)
                await self._fail(
                    item_id, exc, self._settings.outbox_max_attempts if exc.retryable else 1
                )
            except Exception as exc:
                logger.exception("outbox.item_error", error=str(exc))
                await self._fail(item_id, exc, self._settings.outbox_max_attempts)
            else:
                logger.info("outbox.item_done")

    async def _execute(self, item_id: int, item_type: str, payload: dict, attempts: int) -> None:
        if item_type == OUTBOX_TYPE_SEND_TEXT:
            await self._send_text(item_id, payload)
            return
        if item_type == OUTBOX_TYPE_SLACK_ALERT:
            await alerts.deliver(self._sessionmaker, self._slack, self._settings, item_id)
            await self._finish(item_id)
            return
        if item_type == OUTBOX_TYPE_SLACK_REPORT:
            await agent_reports.deliver(
                self._sessionmaker, self._slack, self._settings, uuid.UUID(payload["report_id"])
            )
            await self._finish(item_id)
            return
        if self._desk is None:
            raise RuntimeError(f"desk engine not configured for {item_type}")
        if item_type == OUTBOX_TYPE_CONVERSATION_TURN:
            await self._desk.process_turn(
                payload, attempts=attempts, max_attempts=self._settings.outbox_max_attempts
            )
        elif item_type == OUTBOX_TYPE_ORDER_EXTRACT:
            await self._desk.process_extraction(payload, outbox_item_id=item_id)
        elif item_type == OUTBOX_TYPE_LABWIN_CREATE:
            await self._desk.process_write(
                payload,
                outbox_item_id=item_id,
                writes_paused=self._settings.writes_paused_for(payload["tenant_slug"]),
                attempts=attempts,
                max_attempts=self._settings.outbox_max_attempts,
            )
        else:
            raise ValueError(f"unknown outbox item type: {item_type}")
        await self._finish(item_id)

    async def _send_text(self, item_id: int, payload: dict) -> None:
        """Send, then log the outbound and finish the item in one transaction.

        A text with options goes as buttons or a list (ADR 0078). If Meta
        refuses that for good, the options go as plain text: the patient
        always gets the question."""
        body = payload["body"]
        offered = options.Choices.from_payload(payload.get("choices"))
        content = options.as_text(body, offered)
        # From the number the patient wrote to (ADR 0089), read at send time
        # so items queued before a number moved still leave from the right one.
        async with self._sessionmaker() as session:
            sender = await ConversationRepository(session).sender_number(
                uuid.UUID(payload["conversation_id"])
            )
        # No number (rows from before numbers): the unbound provider refuses to send.
        whatsapp = self._whatsapp.sender(sender) if sender else self._whatsapp
        if offered is None:
            wa_message_id = await whatsapp.send_text(payload["to"], body)
        else:
            try:
                wa_message_id = await whatsapp.send_options(
                    payload["to"],
                    body,
                    offered.to_payload()["options"],
                    offered.button,
                )
            except WhatsAppError as exc:
                if exc.retryable:
                    raise
                log.warning("outbox.options_refused", outbox_id=item_id, error=str(exc))
                content = options.fallback_text(body, offered)
                wa_message_id = await whatsapp.send_text(payload["to"], content)
        async with self._sessionmaker() as session, session.begin():
            await MessageRepository(session).append_outbound(
                conversation_id=uuid.UUID(payload["conversation_id"]),
                type="text",
                content=content,
                wa_message_id=wa_message_id or None,
                # Old pending items predate the source field: all were agent writes.
                source=payload.get("source", "agent"),
                # Who wrote a human message (ADR 0085); absent on older items.
                operator_id=(
                    uuid.UUID(payload["operator_id"]) if payload.get("operator_id") else None
                ),
            )
            await self._finish_in(session, item_id)

    async def _finish(self, item_id: int) -> None:
        async with self._sessionmaker() as session, session.begin():
            await self._finish_in(session, item_id)

    @staticmethod
    async def _finish_in(session: AsyncSession, item_id: int) -> None:
        """Mark done unless the handler already did or the row is gone
        (``/reset`` purges a conversation's queue, including a running turn)."""
        item = await session.get(OutboxItem, item_id)
        if item is not None and item.status != STATUS_DONE:
            await OutboxRepository(session).mark_done(item)

    async def _requeue(self, item_id: int, reason: str) -> None:
        """Run it again now, without spending an attempt."""
        try:
            async with self._sessionmaker() as session, session.begin():
                item = await session.get(OutboxItem, item_id)
                if item is not None and item.status == STATUS_PROCESSING:
                    await OutboxRepository(session).requeue(item, reason)
        except Exception:  # the lease expires and the item is retried
            log.exception("outbox.requeue_failed", outbox_id=item_id)

    async def _fail(self, item_id: int, exc: BaseException, max_attempts: int) -> None:
        """Record the failure; a dead-lettered conversation effect hands the
        patient to a person instead of leaving them without a reply.

        A text that dies (ADR 0093) is logged in the thread as `undelivered`
        with the reason, in the same transaction that dead-letters it, so it
        is recorded once. The agent's own text then derives the conversation,
        telling the patient nothing: the channel to them is what failed."""
        error = str(exc)
        dead = False
        conversation_id = None
        item_type = None
        derive_dead_send = False
        try:
            async with self._sessionmaker() as session, session.begin():
                item = await session.get(OutboxItem, item_id)
                if item is not None and item.status == STATUS_PROCESSING:
                    dead = await OutboxRepository(session).mark_failed_attempt(
                        item, error, max_attempts
                    )
                    conversation_id, item_type = item.conversation_id, item.type
                    if dead and item_type == OUTBOX_TYPE_SEND_TEXT and conversation_id:
                        derive_dead_send = await self._record_undelivered(session, item, exc)
                    if dead:
                        await self._alert_dead(session, item_type, exc, conversation_id)
        except Exception:  # the lease expires and the item is retried
            log.exception("outbox.fail_record_failed", outbox_id=item_id)
            return
        if derive_dead_send:
            log.error("outbox.send_dead", outbox_id=item_id, error=error)
            try:
                async with self._sessionmaker() as session, session.begin():
                    await handoff.give_up(
                        session, conversation_id, reason=f"send failed: {error}", notify=False
                    )
            except Exception:  # the item is already dead; log, never loop
                log.exception("outbox.give_up_failed", outbox_id=item_id)
            return
        if dead and conversation_id is not None and item_type in _GIVE_UP_TYPES:
            log.error("outbox.dead_letter", outbox_id=item_id, type=item_type)
            if self._desk is not None:
                try:
                    await self._desk.give_up(conversation_id, reason=f"{item_type} failed: {error}")
                except Exception:  # the item is already dead; log, never loop
                    log.exception("outbox.give_up_failed", outbox_id=item_id)

    async def _alert_dead(
        self,
        session: AsyncSession,
        item_type: str,
        exc: BaseException,
        conversation_id: uuid.UUID | None,
    ) -> None:
        """Tell the developers in Slack (ADR 0095), in the transaction that
        dead-letters the item. A dead text has its own alert."""
        if item_type == OUTBOX_TYPE_SEND_TEXT:
            await self._alerts.whatsapp_refused(
                session,
                handoff.send_failure_reason(exc),
                getattr(exc, "meta_code", None),
                conversation_id,
            )
            return
        await self._alerts.dead_letter(
            session,
            item_type,
            str(exc),
            conversation_id,
            derived=conversation_id is not None and item_type in _GIVE_UP_TYPES,
        )

    @staticmethod
    async def _record_undelivered(
        session: AsyncSession, item: OutboxItem, exc: BaseException
    ) -> bool:
        """Log a dead text in its thread; True when it was the agent's."""
        payload = item.payload
        source = payload.get("source", "agent")
        offered = options.Choices.from_payload(payload.get("choices"))
        await MessageRepository(session).append_undelivered(
            conversation_id=item.conversation_id,
            text=options.as_text(payload["body"], offered),
            reason=handoff.send_failure_reason(exc),
            source=source,
            operator_id=uuid.UUID(payload["operator_id"]) if payload.get("operator_id") else None,
        )
        return source == "agent"
