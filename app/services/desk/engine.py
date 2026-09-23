"""The desk engine: one patient turn, from unhandled messages to one reply (ADR 0061).

`process_turn` is the `conversation_turn` job. It loads the conversation,
its open form and every unhandled inbound message (a burst is one turn),
runs the model with the desk tools for at most `max_steps` steps, and
applies the result in one transaction: form, handled messages, the reply,
the conversation state, any LabWin write to enqueue, and the turn
transcript for the operator. Nothing is applied if the conversation moved
underneath (optimistic `version`); the worker retries the job.

What the model never decides: which messages are consumed, the text of
messages with consequences (templates), whether a write happens (the
confirmation guard), and when a person takes over after repeated failures.
A transient model failure raises so the worker retries with backoff; the
last attempt derives. The patient is never left without a reply.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.conversation import ConversationState, can_transition, state_for_form
from app.domain.form import FormStatus, IntakeForm
from app.domain.order import OrderExtraction
from app.domain.tenant import Tenant as TenantConfig
from app.models import Conversation, Message, Order, Tenant
from app.observability import mask_digit_runs
from app.prompts.desk import build_desk_system, state_block
from app.providers.llm import LLMError
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import MessageRepository
from app.repositories.outbox import OUTBOX_TYPE_LABWIN_CREATE, OutboxRepository
from app.repositories.requests import RequestRepository, to_form
from app.repositories.turn_debug import TurnDebugRepository
from app.services.desk import templates
from app.services.desk.tools import TOOL_DEFINITIONS, DeskTools, DeskTurn, tool_result_block
from app.services.handoff import derive_to_human, enqueue_reply
from app.services.reset import RESET_ACK_EMOJI, reset_conversation

log = structlog.get_logger(__name__)

RESET_COMMAND = "/reset"
HUMAN_STATES = frozenset(
    {ConversationState.DERIVADO_HUMANO, ConversationState.CONTROLADO_POR_HUMANO}
)
# A photo or a LabWin write is in flight: text is stored, not answered; the
# outcome is the next line (ADR 0047).
IN_FLIGHT = frozenset({FormStatus.EXTRACTING, FormStatus.WRITING})


class StaleTurn(RuntimeError):
    """The conversation changed while the turn ran. The worker retries."""


@dataclass
class _Snapshot:
    conversation_id: uuid.UUID
    tenant: TenantConfig
    tenant_row_id: uuid.UUID
    wa_phone: str
    state: ConversationState
    version: int
    form: IntakeForm
    extraction: OrderExtraction | None
    history: list[Message]
    pending: list[Message]
    # The last closed request, when none is open: so a question after the
    # closing is answered instead of re-opening the same request.
    previous: dict | None = None


@dataclass
class _Outcome:
    reply: str | None
    derive: bool = False
    reason: str = ""
    enqueue_write: bool = False
    validated_data: dict | None = None
    summary_sent: bool = False
    transcript: list[dict] = field(default_factory=list)


class DeskEngine:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        *,
        llm,
        knowledge,
        tables,
        tenants_by_slug: dict[str, TenantConfig],
        whatsapp=None,
        gates_report_only: bool = False,
        reset_command_enabled: bool = False,
        history_limit: int = 60,
        max_steps: int = 4,
    ):
        self._sessionmaker = sessionmaker
        self._llm = llm
        self._knowledge = knowledge
        self._tables = tables
        self._tenants = tenants_by_slug
        self._whatsapp = whatsapp
        self._gates_report_only = gates_report_only
        self._reset_enabled = reset_command_enabled
        self._history_limit = history_limit
        self._max_steps = max_steps

    # -- entry points ------------------------------------------------------------

    async def process_turn(
        self, payload: dict, *, attempts: int = 0, max_attempts: int = 1
    ) -> None:
        conversation_id = uuid.UUID(payload["conversation_id"])
        snap = await self._load(conversation_id)
        if snap is None or not snap.pending:
            return
        logger = log.bind(conversation_id=str(conversation_id))

        if self._is_reset(snap.pending):
            await self._reset(snap)
            logger.info("desk.reset")
            return
        if snap.state in HUMAN_STATES:
            await self._mark_handled(snap)
            logger.info("desk.silenced", state=snap.state.value)
            return
        if snap.form.status in IN_FLIGHT:
            await self._mark_handled(snap)
            logger.info("desk.in_flight_held", status=snap.form.status.value)
            return

        texts = [m for m in snap.pending if m.type == "text" and (m.content or "").strip()]
        if any(m.type == "image" for m in snap.pending):
            # The photo path lands with ADR 0061 increment 7.
            outcome = _Outcome(
                reply=templates.HANDOFF, derive=True, reason="photo path not wired yet"
            )
        elif not texts:
            outcome = _Outcome(reply=templates.UNSUPPORTED_MEDIA)
        else:
            outcome = await self._converse(snap, texts, attempts, max_attempts)
        await self._apply(snap, outcome)
        logger.info(
            "desk.turn_applied",
            derived=outcome.derive,
            status=snap.form.status.value,
            steps=len(outcome.transcript),
        )

    async def give_up(self, conversation_id: uuid.UUID, *, reason: str) -> None:
        """A conversation effect failed for good: tell the patient a person
        takes over, derive, close the form and consume what they wrote."""
        async with self._sessionmaker() as session, session.begin():
            await ConversationRepository(session).acquire_lock(conversation_id)
            conversation = await session.get(Conversation, conversation_id)
            if conversation is None:
                return
            pending = await MessageRepository(session).unhandled_inbound(conversation_id)
            await MessageRepository(session).mark_handled([m.id for m in pending])
            conversation.version += 1
            if ConversationState(conversation.state) in HUMAN_STATES:
                return
            requests = RequestRepository(session)
            form = await requests.load_open_form(conversation_id, conversation.tenant_id)
            if form.status is not FormStatus.NONE:
                form.status = FormStatus.HUMAN
                await requests.save_form(form)
            await enqueue_reply(session, conversation, templates.HANDOFF)
            await derive_to_human(session, conversation, reason=reason, notify=False)

    async def process_extraction(self, payload: dict, *, outbox_item_id: int) -> None:
        raise NotImplementedError("order extraction outcome: ADR 0061 increment 7")

    async def process_write(self, payload: dict, **_: object) -> None:
        raise NotImplementedError("LabWin write: ADR 0061 increment 8")

    # -- load --------------------------------------------------------------------

    async def _load(self, conversation_id: uuid.UUID) -> _Snapshot | None:
        async with self._sessionmaker() as session:
            conversation = await session.get(Conversation, conversation_id)
            if conversation is None:
                return None
            tenant_row = await session.get(Tenant, conversation.tenant_id)
            tenant = self._tenants.get(tenant_row.slug) if tenant_row else None
            if tenant is None:
                log.warning("desk.unknown_tenant", conversation_id=str(conversation_id))
                return None
            messages = MessageRepository(session)
            pending = await messages.unhandled_inbound(conversation_id)
            history = await self._history(session, conversation_id)
            requests = RequestRepository(session)
            form = await requests.load_open_form(conversation_id, conversation.tenant_id)
            previous = None
            if form.id is None:
                latest = await requests.latest_for_conversation(conversation_id)
                if latest is not None:
                    previous = to_form(latest).state_for_model()
            extraction = None
            if form.order_id is not None:
                order = await session.get(Order, form.order_id)
                if order is not None and order.extraction:
                    extraction = OrderExtraction.model_validate(order.extraction)
            return _Snapshot(
                conversation_id=conversation_id,
                tenant=tenant,
                tenant_row_id=conversation.tenant_id,
                wa_phone=conversation.wa_phone,
                state=ConversationState(conversation.state),
                version=conversation.version,
                form=form,
                extraction=extraction,
                history=history,
                pending=pending,
                previous=previous,
            )

    async def _history(self, session: AsyncSession, conversation_id: uuid.UUID) -> list[Message]:
        stmt = (
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at.desc(), Message.id.desc())
            .limit(self._history_limit)
        )
        rows = list((await session.execute(stmt)).scalars())
        rows.reverse()
        return rows

    # -- the model -----------------------------------------------------------------

    async def _converse(
        self, snap: _Snapshot, texts: list[Message], attempts: int, max_attempts: int
    ) -> _Outcome:
        if self._llm is None:
            return _Outcome(reply=templates.HANDOFF, derive=True, reason="model not configured")
        turn = DeskTurn(
            tenant=snap.tenant,
            form=snap.form,
            knowledge=self._knowledge,
            tables=self._tables,
            extraction=snap.extraction,
            patient_text="\n".join(m.content or "" for m in texts),
            now=datetime.now(UTC),
            last_inbound_at=max(m.created_at for m in snap.pending),
            ready_at_start=snap.form.status is FormStatus.READY,
            gates_report_only=self._gates_report_only,
        )
        tools = DeskTools(turn)
        messages = self._messages(snap)
        system = build_desk_system(snap.tenant)
        transcript: list[dict] = []
        # Text the model writes next to its tool calls is part of the reply:
        # all steps are joined into one message (never several bubbles).
        said: list[str] = []
        finished = False

        for step in range(1, self._max_steps + 1):
            try:
                response = await self._llm.desk_turn(
                    system=system,
                    messages=messages,
                    tools=TOOL_DEFINITIONS,
                    conversation_id=str(snap.conversation_id),
                    tenant_id=snap.tenant.id,
                    step=step,
                )
            except LLMError as exc:
                if exc.retryable and attempts + 1 < max_attempts:
                    raise
                return _Outcome(
                    reply=templates.HANDOFF,
                    derive=True,
                    reason=f"model failed: {exc}",
                    transcript=transcript,
                )
            if response.stop_reason == "refusal":
                return _Outcome(
                    reply=templates.HANDOFF,
                    derive=True,
                    reason="model refusal",
                    transcript=transcript,
                )
            text_out = "".join(b.text for b in response.content if b.type == "text").strip()
            if text_out:
                said.append(text_out)
            tool_uses = [b for b in response.content if b.type == "tool_use"]
            entry: dict = {
                "step": step,
                "stop": response.stop_reason,
                "text": text_out,
                "tools": [],
            }
            transcript.append(entry)
            if response.stop_reason != "tool_use" or not tool_uses:
                finished = True
                break
            messages.append({"role": "assistant", "content": response.content})
            results = []
            for block in tool_uses:
                result, is_error = await tools.run(block.name, dict(block.input))
                entry["tools"].append(
                    {"name": block.name, "input": block.input, "result": result, "error": is_error}
                )
                results.append(tool_result_block(block.id, result, is_error))
            messages.append({"role": "user", "content": results})
            if turn.terminal is not None:
                finished = True
                break

        outcome = _Outcome(
            reply=None,
            enqueue_write=turn.enqueue_write,
            validated_data=turn.validated_data,
            transcript=transcript,
        )
        if turn.terminal is not None:
            outcome.reply = turn.terminal.message
            if _first_touch(snap) and turn.terminal.kind != "handoff":
                outcome.reply = f"{templates.greeting(snap.tenant.name)} {outcome.reply}"
            if turn.terminal.kind == "closing_walk_in" and turn.citations:
                outcome.reply += "\n\n" + "\n\n".join(turn.citations)
            outcome.derive = turn.terminal.kind == "handoff"
            outcome.summary_sent = turn.terminal.kind == "summary"
            outcome.reason = turn.terminal.reason
            return outcome
        reply = "\n\n".join(said)
        if not finished or not reply:
            outcome.reply = templates.HANDOFF
            outcome.derive = True
            outcome.reason = "no reply after tool loop" if not finished else "empty reply"
            return outcome
        outcome.reply = reply
        if turn.citations:
            outcome.reply += "\n\n" + "\n\n".join(turn.citations)
        return outcome

    def _messages(self, snap: _Snapshot) -> list[dict]:
        """The conversation as API messages, append-only so the prefix caches.

        The unhandled burst is the last user message, with the state block."""
        pending_ids = {m.id for m in snap.pending}
        items: list[dict] = []
        for message in snap.history:
            if message.id in pending_ids:
                continue
            role = "user" if message.direction == "in" else "assistant"
            text = _render(message)
            if not text:
                continue
            if items and items[-1]["role"] == role:
                items[-1]["content"] += "\n" + text
            else:
                items.append({"role": role, "content": text})
        while items and items[0]["role"] == "assistant":
            items.pop(0)
        first_touch = _first_touch(snap)
        burst = "\n".join(t for t in (_render(m) for m in snap.pending) if t)
        items.append(
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": burst or "[Sistema] (mensaje vacío)"},
                    {
                        "type": "text",
                        "text": state_block(
                            snap.form.state_for_model(),
                            first_touch=first_touch,
                            previous=snap.previous,
                        ),
                    },
                ],
            }
        )
        return items

    # -- apply -------------------------------------------------------------------

    async def _apply(self, snap: _Snapshot, outcome: _Outcome) -> None:
        form = snap.form
        if outcome.derive and form.status not in (FormStatus.NONE, FormStatus.HUMAN):
            form.status = FormStatus.HUMAN
        async with self._sessionmaker() as session, session.begin():
            conversations = ConversationRepository(session)
            await conversations.acquire_lock(snap.conversation_id)
            conversation = await session.get(Conversation, snap.conversation_id)
            if conversation.version != snap.version:
                raise StaleTurn(f"version {conversation.version} != {snap.version}")
            current = ConversationState(conversation.state)
            await MessageRepository(session).mark_handled([m.id for m in snap.pending])
            await self._record_transcript(session, snap, outcome)
            conversation.version += 1
            if current in HUMAN_STATES:
                # An operator took the thread while the model ran: their call.
                log.info("desk.reply_discarded", conversation_id=str(snap.conversation_id))
                return

            if outcome.summary_sent:
                # The guard counts answers from the moment the summary exists,
                # on the database clock — the one `messages.created_at` uses.
                form.summary_sent_at = (await session.execute(select(func.now()))).scalar_one()
            await RequestRepository(session).save_form(form)
            if outcome.validated_data is not None and form.order_id is not None:
                order = await session.get(Order, form.order_id)
                if order is not None:
                    order.validated_data = outcome.validated_data
            if outcome.reply:
                await enqueue_reply(session, conversation, outcome.reply)
            if outcome.derive:
                await derive_to_human(session, conversation, reason=outcome.reason, notify=False)
                return

            target = state_for_form(form, current)
            if target != current:
                if not can_transition(current, target):
                    await derive_to_human(
                        session, conversation, reason=f"invalid transition {current} -> {target}"
                    )
                    return
                await conversations.set_state(conversation, target.value)
            if outcome.enqueue_write:
                await OutboxRepository(session).enqueue(
                    OUTBOX_TYPE_LABWIN_CREATE,
                    {
                        "conversation_id": str(snap.conversation_id),
                        "tenant_slug": snap.tenant.id,
                        "order_id": str(form.order_id) if form.order_id else None,
                        "request_id": str(form.id) if form.id else None,
                        "sede_id": form.value("sede_id"),
                    },
                )

    async def _record_transcript(
        self, session: AsyncSession, snap: _Snapshot, outcome: _Outcome
    ) -> None:
        """One dossier row per turn, on the last message of the burst. Digits masked."""
        last = snap.pending[-1]
        await TurnDebugRepository(session).insert(
            conversation_id=snap.conversation_id,
            inbound_message_id=last.id,
            patient_text=mask_digit_runs("\n".join(_render(m) for m in snap.pending)),
            haiku=mask_digit_runs(
                {
                    "engine": "desk",
                    "status": "derived" if outcome.derive else "ok",
                    "reason": outcome.reason,
                    "reply": outcome.reply,
                    "transcript": outcome.transcript,
                }
            ),
            jev={},
        )

    async def _mark_handled(self, snap: _Snapshot) -> None:
        async with self._sessionmaker() as session, session.begin():
            await MessageRepository(session).mark_handled([m.id for m in snap.pending])

    # -- /reset (non-production, ADR 0016/0046) ----------------------------------

    def _is_reset(self, pending: list[Message]) -> bool:
        return self._reset_enabled and any(
            m.type == "text" and (m.content or "").strip().lower() == RESET_COMMAND for m in pending
        )

    async def _reset(self, snap: _Snapshot) -> None:
        """Wipe first, then 👍 on the command: testers read it as "ready"."""
        command = next(
            m for m in snap.pending if (m.content or "").strip().lower() == RESET_COMMAND
        )
        async with self._sessionmaker() as session, session.begin():
            await reset_conversation(session, snap.conversation_id)
        if self._whatsapp is None or not command.wa_message_id:
            return
        try:
            await self._whatsapp.react(snap.wa_phone, command.wa_message_id, RESET_ACK_EMOJI)
        except Exception as exc:  # noqa: BLE001 — the wipe already committed
            log.warning("desk.reset_react_failed", error=repr(exc))


def _first_touch(snap: _Snapshot) -> bool:
    """First turn of the thread: nothing sent and nothing answered before.
    Checking only outbound rows would re-greet while the first reply still
    sits in the outbox."""
    pending_ids = {m.id for m in snap.pending}
    return not any(m.direction == "out" or m.id not in pending_ids for m in snap.history)


def _render(message: Message) -> str:
    """One stored message as conversation text for the model."""
    if message.direction == "in":
        if message.type == "text":
            return (message.content or "").strip()
        if message.type == "image":
            return "[Sistema] El paciente mandó una foto."
        return f"[Sistema] El paciente mandó un mensaje de tipo {message.type}."
    text = (message.content or "").strip()
    if message.source == "human":
        return f"[Operador] {text}"
    return text
