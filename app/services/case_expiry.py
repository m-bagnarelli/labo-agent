"""Close requests the patient left open for a day (ADR 0090).

The help-desk norm: a case waiting on the customer closes on its own after a
while, and the customer's next message opens a new one. Here the while is
`CASE_IDLE` (24 h, WhatsApp's customer service window: past it the bot could
not write anyway). Only what the bot holds closes — COLLECTING (and a legacy READY row). A
handed-off or taken case is a person's, never closed by time; EXTRACTING and
WRITING are the system's own (the watchdog's, roadmap T7).

A close leaves the request `ABANDONED`, the conversation in general chat and a
`case_resolutions` row with outcome `abandoned` and no operator, so the queue
shows it under «Cerradas». Nothing is sent to the patient.
"""

import asyncio
import uuid
from datetime import UTC, datetime

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.conversation import CASE_IDLE, EXPIRABLE_STATES, ConversationState
from app.domain.form import FormStatus
from app.domain.resolution import CaseOutcome
from app.models import CaseResolution, Conversation, Message
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import UNDELIVERED_TYPE, MessageRepository
from app.repositories.requests import RequestRepository
from app.repositories.resolutions import ResolutionRepository

log = structlog.get_logger(__name__)

# A sweep closes at most this many; the next one takes the rest.
_BATCH = 100


def _last_inbound():
    return (
        select(func.max(Message.created_at))
        .where(Message.conversation_id == Conversation.id, Message.direction == "in")
        .scalar_subquery()
    )


def _last_direction():
    return (
        select(Message.direction)
        # A text that never reached the patient (ADR 0093) is not the bot speaking.
        .where(Message.conversation_id == Conversation.id, Message.type != UNDELIVERED_TYPE)
        .order_by(Message.created_at.desc())
        .limit(1)
        .scalar_subquery()
    )


async def expire_idle_cases(
    sessionmaker: async_sessionmaker[AsyncSession], now: datetime | None = None
) -> int:
    """Close every expirable request idle past `CASE_IDLE`. Returns how many."""
    cutoff = (now or datetime.now(UTC)) - CASE_IDLE
    async with sessionmaker() as session:
        ids = list(
            (
                await session.execute(
                    select(Conversation.id)
                    .where(
                        Conversation.state.in_([s.value for s in EXPIRABLE_STATES]),
                        func.coalesce(_last_inbound(), Conversation.state_changed_at) < cutoff,
                        # The bot spoke last: the patient owes the answer. A message
                        # of theirs left unanswered is the lab's debt (the watchdog's,
                        # T7), not an abandonment.
                        func.coalesce(_last_direction(), "out") == "out",
                    )
                    .limit(_BATCH)
                )
            ).scalars()
        )
    closed = 0
    for conversation_id in ids:
        try:
            if await _expire_one(sessionmaker, conversation_id, cutoff):
                closed += 1
        except Exception:  # one bad row must not stop the sweep
            log.exception("case_expiry.failed", conversation_id=str(conversation_id))
    return closed


async def _expire_one(
    sessionmaker: async_sessionmaker[AsyncSession], conversation_id: uuid.UUID, cutoff: datetime
) -> bool:
    async with sessionmaker() as session, session.begin():
        await ConversationRepository(session).acquire_lock(conversation_id)
        conversation = await session.get(Conversation, conversation_id, populate_existing=True)
        if conversation is None:
            return False
        # Re-checked under the lock: the patient may have written since the scan.
        messages = MessageRepository(session)
        last_inbound = await messages.last_inbound_at(conversation_id)
        if (last_inbound or conversation.state_changed_at) >= cutoff:
            return False
        if await messages.unhandled_inbound(conversation_id):
            return False
        return await close_abandoned(session, conversation, cutoff)


async def close_abandoned(
    session: AsyncSession, conversation: Conversation, cutoff: datetime
) -> bool:
    """Close the conversation's request as abandoned when the bot holds it.
    The caller holds the conversation lock and checked the patient is idle
    since before `cutoff`. Unhandled messages from before it are history; a
    newer one (the patient just came back) stays for its turn."""
    current = ConversationState(conversation.state)
    if current not in EXPIRABLE_STATES:
        return False
    request = await RequestRepository(session).get_open(conversation.id)
    if request is not None:
        request.status = FormStatus.ABANDONED.value
    messages = MessageRepository(session)
    stale = [
        m.id for m in await messages.unhandled_inbound(conversation.id) if m.created_at < cutoff
    ]
    await messages.mark_handled(stale)
    await ResolutionRepository(session).add(
        CaseResolution(
            conversation_id=conversation.id,
            request_id=request.id if request is not None else None,
            order_id=request.order_id if request is not None else None,
            operator_id=None,
            outcome=CaseOutcome.ABANDONED.value,
            protocol=None,
            from_state=current.value,
        )
    )
    await ConversationRepository(session).set_state(conversation, ConversationState.INICIO.value)
    # A turn already in flight on the old snapshot is stale and retried.
    conversation.version += 1
    log.info(
        "case_expiry.closed",
        conversation_id=str(conversation.id),
        from_state=current.value,
        request_id=str(request.id) if request is not None else None,
    )
    return True


class CaseSweeper:
    """Runs `expire_idle_cases` every `interval` seconds in the API process,
    next to the outbox worker (ADR 0003)."""

    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], interval: float):
        self._sessionmaker = sessionmaker
        self._interval = interval
        self._stopping = asyncio.Event()

    async def run_forever(self) -> None:
        log.info("case_expiry.sweeper_started", interval=self._interval)
        while not self._stopping.is_set():
            try:
                closed = await expire_idle_cases(self._sessionmaker)
                if closed:
                    log.info("case_expiry.sweep", closed=closed)
            except Exception:  # the sweeper must never die on one bad pass
                log.exception("case_expiry.sweep_failed")
            try:
                await asyncio.wait_for(self._stopping.wait(), timeout=self._interval)
            except TimeoutError:
                pass

    def stop(self) -> None:
        self._stopping.set()
