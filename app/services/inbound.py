"""Inbound message pipeline: dedupe → decide (FSM + LLM) → reply.

Two transactions per message (ADR 0005):

- Tx1 persists the inbound exactly once (dedupe + advisory lock, unchanged
  from F0) and snapshots the conversation state + recent history + context.
  It commits before any slow work, so the message survives whatever happens next.
- The decision runs outside any transaction: it may include an LLM call that
  takes seconds, and neither the advisory lock nor a DB connection may be
  held that long.
- Tx2 re-acquires the lock, re-reads the state (an operator may have taken
  control while the model was thinking — in that case the drafted reply is
  discarded and the agent stays silent), then applies the validated state
  transition and enqueues the reply in the same transaction (F0 invariant).

Order photos add a second beat (F3.1, durable): the ack goes out in Tx2 and an
`order_extract` outbox item is enqueued **in the same transaction**; the outbox
worker runs the extraction pipeline (download → bucket → vision) *outside* the
claim transaction (ADR 0005 — no lock or connection held across model latency)
and applies its outcome in a final transaction with the same state re-check.
The order row and the reply commit atomically there, keyed by `wa_message_id`
(idempotent — a crash mid-pipeline leaves the item pending and a retry redoes
it without duplicating orders). The post-extraction flow is a deterministic
chain — name, stamp and diagnosis are never recited; confirmation lists
practices + sede + DNI last 4 (ADR 0025 as amended by ADR 0033). Each step
asks only what is needed to move forward:

    coverage (or ask) → sede (if undefined) → dni (if the order lacks it,
    validated against LabWin) → closing ("acercate a [sede]").

Structural guarantee: every accepted message produces either a reply or a
derivation-with-reply. Any failure while deciding — LLMError,
KnowledgeUnavailable, ExtractionError, anything — degrades to
DERIVADO_HUMANO with a fixed message; no input leaves a patient without an
answer (F1 exit criterion). Transitions are part of that guarantee: a target
the FSM does not declare reachable derives too, rather than replying from a
state that never moved (ADR 0017). `ALLOWED_ACTS` declares every dialogue
act this module may apply in a given status, and the app refuses to boot if
`decide()` can emit an act the table does not allow (ADR 0034).

The LLM proposes, this service disposes: intents, insurer mentions and the
raw extraction coming back from the models are inputs to deterministic code;
coverage conditions are quoted verbatim from the sheet, appended by code,
never rewritten.

Since ADR 0030 every patient text turn is also read once into a `TurnProposal`
(`interpret_turn`) before the routing below runs. It is logged on every turn
so the interpreter can be judged on real traffic. Sin-orden is a first-class
request kind (ADR 0034): it writes LabWin after confirmation, including
particular; unmatched practices derive.

Since ADR 0032 those entities are also *kept*. Every text turn runs through
`services/validators.py` and whatever survives is written to the scratchpad
(`app/domain/scratchpad.py`, stored under `context["scratchpad"]`), with the
source it came from.

Since ADR 0033 the router is `interpret → validate/merge → decide → compose →
apply`. `decide()` (app/services/turn.py) is the policy: it returns
`DialogueAct`s, a `ReplyBrief`, and a request-status target. `render()`
calls Haiku `compose_reply` from that brief and appends inherited sheet/hours
strings; it does not own wording (ADR 0043). Empty compose derives. The model
never chooses what to do. ADR 0034 collapsed the wizard states onto
the `requests` row; `_apply_decision` fails closed on an act not allowed in
the current status.
"""

import asyncio
import uuid
from dataclasses import dataclass, field, replace

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.acts import InvitePhoto, Refuse
from app.domain.conversation import ALLOWED_ACTS, ConversationState, act_allowed, can_transition
from app.domain.order import OrderExtraction, OrderStatus
from app.domain.request import (
    REQUEST_CONTEXT_KEY,
    RequestForm,
    RequestKind,
    RequestStatus,
    load_request,
)
from app.domain.scratchpad import (
    SCRATCHPAD_KEY,
    FactSource,
    Scratchpad,
    load_scratchpad,
    masked_fields,
)
from app.domain.tenant import Sede as SedeConfig
from app.domain.tenant import Tenant as TenantConfig
from app.domain.turn import TurnIntent, TurnProposal
from app.models import Conversation, LabwinWrite, Order, OutboxItem
from app.prompts.turn import build_turn_prompt
from app.providers.knowledge import CoverageEntry
from app.providers.labwin import LabWinError, LabWinProvider
from app.providers.typesafe import choices_agree
from app.providers.whatsapp import InboundMessage
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import MessageRepository
from app.repositories.orders import OrderRepository
from app.repositories.outbox import (
    OUTBOX_TYPE_LABWIN_CREATE,
    OUTBOX_TYPE_ORDER_EXTRACT,
    OutboxRepository,
)
from app.repositories.requests import RequestRepository
from app.repositories.tenants import TenantRepository
from app.services.brief import is_first_touch
from app.services.coverage import InsurerMatch, match_insurer
from app.services.handoff import derive_to_human, enqueue_reply
from app.services.intake import build_pacientes_payload
from app.services.preparation import preparation_note
from app.services.render import render
from app.services.reset import ResetCounts, reset_conversation
from app.services.security import SECURITY_REPLY, detect_injection
from app.services.turn import (
    DECLARED_POLICY_ACTS,
    Gates,
    Knowledge,
    PolicyDecision,
    TurnForm,
    decide,
    extraction_needs_retake,
)
from app.services.turn import (
    extract_dni as _extract_dni,
)
from app.services.turn_debug import (
    RecordingLLM,
    haiku_payload,
    jev_payload,
    persist_haiku_render,
    persist_jev,
    persist_open_turn,
)
from app.services.validators import (
    Ambiguous,
    claimed_practice_names,
    resolve_insurer,
    resolve_sede,
    validate_dni,
)

log = structlog.get_logger(__name__)

# Dev-only command (ADR 0016): wipes the conversation so a tester can re-run a
# flow from scratch. Matched exactly, never as a substring — this is checked
# before detect_injection, so the trigger must not be smuggleable inside other
# text. Enabled per environment; see InboundService.__init__.
RESET_COMMAND = "/reset"

HUMAN_STATES = frozenset(
    {ConversationState.DERIVADO_HUMANO, ConversationState.CONTROLADO_POR_HUMANO}
)
# States where a text message enters the general-query LLM loop.
LLM_STATES = frozenset({ConversationState.INICIO, ConversationState.DONE})
# Work is already running for this conversation (vision, or the LabWin write)
# and its outcome will arrive from the outbox worker. A text turn here gets a
# fixed acknowledgement whatever it says, so interpreting it would buy nothing
# and only add latency for a patient who is already waiting (ADR 0030).
IN_FLIGHT_STATES = frozenset({ConversationState.EXTRACTING, ConversationState.WRITING})

# Reserved for F4 (payments): no route reaches them.
_UNWIRED_STATES = frozenset({ConversationState.ESPERANDO_PAGO, ConversationState.PAGO_CONFIRMADO})


def undeclared_policy_acts() -> list[tuple[ConversationState, str]]:
    """Acts `decide()` declares it can emit that `ALLOWED_ACTS` does not allow.

    Empty is the only healthy answer. Anything here would, at runtime, derive a
    patient mid-flow (ADR 0017/0034) instead of doing what the policy intends.
    """
    missing: list[tuple[ConversationState, str]] = []
    for state, acts in DECLARED_POLICY_ACTS.items():
        allowed = ALLOWED_ACTS.get(state, frozenset())
        for act_type in sorted(acts, key=lambda t: t.__name__):
            if act_type not in allowed:
                missing.append((state, act_type.__name__))
    return missing


def assert_acts_declared() -> None:
    """Boot gate: refuse to start when `decide()` can emit an act the status
    table does not allow.

    Loud at deploy time beats silent in a conversation. Called from
    `create_app`. Replaces `assert_router_edges_are_declared` (ADR 0017)
    now that wizard edges are gone (ADR 0034).
    """
    undeclared = undeclared_policy_acts()
    if undeclared:
        detail = ", ".join(f"{state.value}:{name}" for state, name in undeclared)
        raise RuntimeError(f"decide() can emit acts ALLOWED_ACTS does not allow: {detail}")


# Kept as a name `create_app` / old imports can call; same gate.
assert_router_edges_are_declared = assert_acts_declared


# Patient-facing WhatsApp copy is composed from a ReplyBrief (ADR 0043).
# Injection refusal is the exception: a fixed string in security.py (ADR 0008).
# `_decision_code_path` labels the Jev shadow line from acts, not from copy.


@dataclass(frozen=True)
class _Decision:
    """What a transaction must apply for one inbound message (or for the
    outcome of the extraction pipeline)."""

    reply_body: str | None  # when derive=True, None falls back to the fixed handoff copy
    target_state: ConversationState | None = None  # None = keep current state
    derive: bool = False
    reason: str = ""
    # Merged into conversations.context in the same transaction.
    context_updates: dict = field(default_factory=dict)
    # Effects enqueued in the same transaction as the state change (F0
    # invariant). Each is an (outbox type, payload) pair — e.g. the durable
    # `order_extract` item that runs the extraction pipeline in the worker.
    outbox_items: list[tuple[str, dict]] = field(default_factory=list)
    # F3.2: validated data (gate outcome) to persist on the order row in the
    # same transaction as the state change.
    order_validated_data: dict | None = None
    acts: tuple = ()
    request: RequestForm | None = None
    synthetic_extraction: dict | None = None


def _merged(context: dict, updates: dict) -> dict:
    merged = dict(context)
    merged.update(updates)
    return merged


# The yes/no the flow is waiting on for a fact it inferred rather than was
# told: `{"field": "sede" | "dni" | "insurer", "value": ...}` under
# `conversations.context`. Written by `decide()`; capture still needs the key
# name to clear it on a new photo (imported from app.services.turn).

# Which pending question is *asking* for each scratchpad field. A value that
# arrives while the desk is waiting for it is an answer, and an answer is
# `stated` whatever else the interpreter made of the turn.
_QUESTION_PENDING: dict[str, str] = {
    "sede": "sede",
    "dni": "dni",
    "insurer": "obra_social",
    "particular": "obra_social",
    "practices": "practices",
}

# A fact that shows up inside a question of the patient's is `inferred`:
# "¿hasta qué hora abren en Wilde?" says where they are looking, not where
# they will come.
_FAQ_INTENTS = frozenset({TurnIntent.FAQ_HOURS, TurnIntent.FAQ_COVERAGE, TurnIntent.FAQ_PREP})


@dataclass(frozen=True)
class _TurnCapture:
    """What one text turn added to the scratchpad (ADR 0032).

    `changed` is what this turn wrote, which is not the same as what the
    scratchpad holds: it is how a branch can tell "the patient just named
    Quilmes" from "Quilmes has been on the paper since Tuesday".
    """

    scratchpad: Scratchpad
    changed: frozenset[str] = frozenset()

    @property
    def context_updates(self) -> dict:
        return {SCRATCHPAD_KEY: self.scratchpad.as_context()} if self.changed else {}

    def stated_now(self, field: str):
        """The value this turn put on the paper as `stated`, or None."""
        if field not in self.changed:
            return None
        fact = self.scratchpad.get(field)
        return fact.value if fact is not None and fact.source is FactSource.STATED else None


# States whose text answer used to go through the Haiku conversational turn.
# Still used to label `jev.shadow` (`_decision_code_path`).
_HAIKU_TEXT_STATES = LLM_STATES | {ConversationState.COLLECTING}


def _decision_code_path(state: ConversationState, decision: "_Decision") -> str:
    """Best-effort label for what `_decide` actually did with this turn.

    Purely descriptive — computed *after* the decision, never read by it — so
    it can never affect the reply or the FSM. Used only by the Jev shadow log
    (`jev.shadow`) to compare against Jev's own label (increment 0, docs/adr/
    0029-jev-shadow-and-order-negation-veto.md)."""
    if any(isinstance(act, Refuse) and act.kind == "injection" for act in decision.acts):
        return "security_block"
    if decision.derive:
        return "derive"
    if any(isinstance(act, InvitePhoto) for act in decision.acts):
        return "order_invite"
    if state in _HAIKU_TEXT_STATES:
        return "haiku_converse"
    if state == ConversationState.EXTRACTING:
        return "extraction_wait"
    if state == ConversationState.WRITING:
        return "labwin_write_wait"
    if state == ConversationState.COLLECTING:
        return "collecting"
    if state == ConversationState.READY:
        return "confirmation_answer"
    return f"other:{state.value}"


class InboundService:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        llm=None,
        knowledge=None,
        tenants_by_slug: dict[str, TenantConfig] | None = None,
        history_limit: int = 20,
        extraction=None,
        patient_lookup=None,
        gates_reader=None,
        write_order=None,
        reset_command_enabled: bool = False,
        gates_report_only: bool = False,
        jev=None,
    ):
        self._sessionmaker = sessionmaker
        self._llm = llm
        self._knowledge = knowledge
        self._tenants_by_slug = tenants_by_slug or {}
        self._history_limit = history_limit
        self._extraction = extraction
        self._patient_lookup = patient_lookup
        # F3.2: async callable (tenant_slug) -> GateTables | None. When set,
        # every settled coverage runs the pre-write gates; None (not wired, or
        # a fetch failure) makes them unavailable (derive) or skipped.
        self._gates_reader = gates_reader
        # F3.3: async callable (tenant_slug, sede_id, intake_payload, tipo_doc,
        # hclin, attempts) -> LabWin response dict, writing against the chosen
        # sede. `attempts` is what tells it whether this is a retry allowed to
        # reuse an existing protocol (ADR 0018). None means the write path is
        # not wired (test/dev shape, or the F2 read-only closing fallback).
        self._write_order = write_order
        # ADR 0016: whether "/reset" is honoured. False (the production wiring)
        # makes the text an ordinary message — never an "unauthorized" reply,
        # which would advertise the command to a patient.
        self._reset_command_enabled = reset_command_enabled
        # ADR 0018: gates observe instead of blocking. Wired from DRY_RUN, so
        # it is on exactly where no external write can happen. Without it the
        # flow cannot be exercised end to end in an environment where LabWin is
        # unreachable — every settled coverage derives — and the derivation
        # blames the patient's order for our own missing connectivity.
        self._gates_report_only = gates_report_only
        # Jev shadow (increment 0, docs/adr/0029): None disables the call
        # outright (missing TYPESAFE_API_KEY, or JEV_SHADOW_ENABLED=false).
        # `_jev_tasks` holds strong references to the fire-and-forget tasks
        # so asyncio cannot garbage-collect one mid-flight; each discards
        # itself on completion.
        self._jev = jev
        self._jev_tasks: set[asyncio.Task] = set()

    async def handle(self, message: InboundMessage) -> bool:
        """Process one inbound message. Returns True if it was accepted, False
        if it was a duplicate or could not be attributed to a tenant."""
        logger = log.bind(wa_message_id=message.wa_message_id, wa_phone=message.from_phone)

        # Tx1 — persist exactly once, snapshot state + history + context.
        async with self._sessionmaker() as session, session.begin():
            tenant = await TenantRepository(session).get_by_wa_phone_number_id(
                message.phone_number_id
            )
            if tenant is None:
                logger.warning("inbound.unknown_tenant", phone_number_id=message.phone_number_id)
                return False
            tenant_slug = tenant.slug

            conversations = ConversationRepository(session)
            conversation = await conversations.get_or_create(tenant.id, message.from_phone)
            await conversations.acquire_lock(conversation.id)
            conversation_id = conversation.id
            logger = logger.bind(conversation_id=str(conversation_id))

            inserted = await MessageRepository(session).insert_inbound_deduped(
                conversation_id=conversation_id,
                wa_message_id=message.wa_message_id,
                type=message.type,
                content=message.text,
                media_ref=message.media_id,
            )
            if inserted is None:
                logger.info("inbound.duplicate_ignored")
                return False

            state = ConversationState(conversation.state)
            context = dict(conversation.context or {})
            history = await MessageRepository(session).recent_history(
                conversation_id, limit=self._history_limit, exclude_message_id=inserted
            )

        logger.info("inbound.accepted", type=message.type, state=state.value)

        # Dev reset (ADR 0016) — handled here, ahead of the HUMAN_STATES return
        # and of _decide, because the state a tester most needs to escape is
        # DERIVADO_HUMANO, which never reaches _decide. Note this also bypasses
        # the operator-owns-this guard: a reset speaks over an operator who took
        # control. Acceptable for a command that is off in production.
        if self._is_reset_command(message):
            counts = await self._reset(conversation_id)
            logger.info("inbound.reset", **counts._asdict())
            return True

        # A human owns this conversation: persist (done) and stay silent.
        if state in HUMAN_STATES:
            logger.info("inbound.silenced", state=state.value)
            return True

        # One structured read of the turn before anything routes on it
        # (ADR 0030). None whenever it does not apply or the call failed, and
        # every branch below still works without it.
        proposal = await self._maybe_interpret_turn(
            message, state, history, tenant_slug, conversation_id
        )

        if message.type == "text" and message.text:
            await persist_open_turn(
                self._sessionmaker,
                conversation_id=conversation_id,
                inbound_message_id=inserted,
                patient_text=message.text,
                haiku=self._haiku_debug(message, state, history, tenant_slug, proposal),
                jev=jev_payload(status="pending" if self._jev is not None else "disabled"),
            )

        # Anything this turn said that survives validation goes on the paper
        # before the routing reads it (ADR 0032), and is persisted with
        # whatever the decision below writes.
        capture = await self._capture_turn(
            message, state, context, proposal, tenant_slug, conversation_id
        )
        context = _merged(context, capture.context_updates)

        original_llm = self._llm
        if self._llm is not None and message.type == "text" and message.text:
            inbound_id = inserted
            self._llm = RecordingLLM(
                self._llm,
                persist=lambda payload: persist_haiku_render(
                    self._sessionmaker, inbound_id, payload
                ),
            )
        try:
            decision = await self._decide(
                message, state, history, context, tenant_slug, conversation_id, proposal, capture
            )
        except Exception as exc:
            # `_decide` promises never to raise, and on 2026-08-22 it did: a
            # TypeError from the LabWin client escaped the whole call and the
            # patient got silence, which is the one outcome AGENTS.md principle 3 rules
            # out. A promise in a docstring is not a guarantee; this is.
            logger.exception("inbound.decide_crashed")
            decision = _Decision(
                reply_body=None, derive=True, reason=f"unhandled error deciding: {exc!r}"
            )
        finally:
            self._llm = original_llm

        # The capture is persisted whatever the decision turned out to be —
        # including a derivation, where the operator reading the dossier is
        # precisely who needs it. A branch that wrote the scratchpad itself
        # (a confirmed inference, a correction) wins: it worked from this
        # same capture.
        if capture.context_updates:
            decision = replace(
                decision,
                context_updates={**capture.context_updates, **decision.context_updates},
            )

        # Jev shadow (increment 0, docs/adr/0029): fire-and-forget, scheduled
        # after the decision so the log line can compare Jev's label to what
        # the code path actually did. Never awaited here — Tx2 below must not
        # wait on a third-party call (AGENTS.md principle 3): this is
        # background work that can finish after the reply is already enqueued.
        if message.type == "text" and message.text:
            self._schedule_jev_shadow(
                conversation_id=conversation_id,
                inbound_message_id=inserted,
                text=message.text,
                state=state,
                context=context,
                decision=decision,
                proposal=proposal,
            )

        # Tx2 — re-check state under the lock, transition + enqueue atomically.
        # (For an order photo the durable `order_extract` item is enqueued here
        # alongside the ack; the outcome arrives via the outbox worker.)
        await self._apply_decision(conversation_id, decision, logger)
        return True

    def _schedule_jev_shadow(
        self,
        *,
        conversation_id: uuid.UUID,
        inbound_message_id: uuid.UUID,
        text: str,
        state: ConversationState,
        context: dict,
        decision: "_Decision",
        proposal: TurnProposal | None = None,
    ) -> None:
        """Fire the shadow classification without awaiting it. Kept as a
        strong-referenced task on `self._jev_tasks` (discarded on completion)
        so it survives past this call's return — this coroutine returns long
        before the shadow call would finish."""
        if self._jev is None:
            return
        task = asyncio.create_task(
            self._jev_shadow(
                conversation_id=conversation_id,
                inbound_message_id=inbound_message_id,
                text=text,
                state=state,
                context=context,
                decision=decision,
                proposal=proposal,
            )
        )
        self._jev_tasks.add(task)
        task.add_done_callback(self._jev_tasks.discard)

    def _haiku_debug(
        self,
        message: InboundMessage,
        state: ConversationState,
        history: list[dict],
        tenant_slug: str,
        proposal: TurnProposal | None,
    ) -> dict:
        """Redacted Haiku payload for the dossier. Status is skipped when the
        interpreter was never called, error when the call failed — never
        confused with a Jev timeout."""
        tenant_config = self._tenants_by_slug.get(tenant_slug)
        system = (
            build_turn_prompt(tenant_config, state)
            if tenant_config is not None and message.text
            else None
        )
        if detect_injection(message.text or ""):
            return haiku_payload(
                system=None,
                history=history,
                user_message=message.text or "",
                proposal=None,
                status="skipped",
                reason="injection",
            )
        if state in IN_FLIGHT_STATES:
            return haiku_payload(
                system=system,
                history=history,
                user_message=message.text or "",
                proposal=None,
                status="skipped",
                reason="in_flight",
            )
        if self._llm is None or tenant_config is None:
            return haiku_payload(
                system=system,
                history=history,
                user_message=message.text or "",
                proposal=None,
                status="skipped",
                reason="not_wired",
            )
        if proposal is None:
            return haiku_payload(
                system=system,
                history=history,
                user_message=message.text or "",
                proposal=None,
                status="error",
                reason="interpret_failed",
            )
        return haiku_payload(
            system=system,
            history=history,
            user_message=message.text or "",
            proposal=proposal,
            status="ok",
        )

    async def _jev_shadow(
        self,
        *,
        conversation_id: uuid.UUID,
        inbound_message_id: uuid.UUID,
        text: str,
        state: ConversationState,
        context: dict,
        decision: "_Decision",
        proposal: TurnProposal | None = None,
    ) -> None:
        """Shadow classification for one text turn (increment 0). Runs
        concurrently with Tx2 — by the time this resolves the patient may
        already have their reply. Zero effect on the reply or the FSM: only
        logs `jev.shadow` comparing Jev's label to what the code path did.
        `TypeSafeProvider.classify_turn` already swallows its own failures
        and returns a `JevShadowCall` with `result=None`; nothing here can
        raise into the caller.

        Since ADR 0030 the line also carries the interpreter's own label and
        whether the two agree on *message kind* (ADR 0038 canonicalizes Haiku
        names onto Choice: `estudio_sin_orden` → `estudio_request`, etc.).
        That number is the point of running Jev in shadow at all: promoting
        it to anything else is a later decision, and this is the evidence it
        will be made on. `turn_intent` is null where there was no
        interpretation to compare against (interpreter not wired, an
        in-flight state, an injection attempt, or a failed call) — which is
        itself worth counting.
        """
        pending_slot = context.get("pending_question")
        call = await self._jev.classify_turn(
            message_text=text,
            state=state.value,
            pending_slot=pending_slot,
            conversation_id=str(conversation_id),
        )
        if call.timed_out:
            jev_status = "timeout"
        elif call.result is None:
            jev_status = "error"
        else:
            jev_status = "ok"
        await persist_jev(
            self._sessionmaker,
            inbound_message_id,
            jev_payload(
                status=jev_status,
                prompt=call.prompt,
                result=call.result,
                error=call.error,
            ),
        )
        if call.result is None:
            return
        result = call.result
        turn_intent = proposal.intent.value if proposal is not None else None
        log.info(
            "jev.shadow",
            conversation_id=str(conversation_id),
            state=state.value,
            pending_slot=pending_slot,
            code_path=_decision_code_path(state, decision),
            jev_choice=result.intent_choice,
            jev_probabilities=result.intent_probabilities,
            jev_confidence=result.intent_confidence,
            turn_intent=turn_intent,
            agrees=(
                None if turn_intent is None else choices_agree(result.intent_choice, turn_intent)
            ),
        )

    async def _maybe_interpret_turn(
        self,
        message: InboundMessage,
        state: ConversationState,
        history: list[dict],
        tenant_slug: str,
        conversation_id: uuid.UUID,
    ) -> TurnProposal | None:
        """Read this turn once, or decide it is not worth reading (ADR 0030).

        Skipped for anything that is not patient text, for the in-flight
        states whose reply is fixed, and for an injection attempt — ADR 0008
        answers those with a canned refusal *without ever calling a model*,
        and an interpreter call would break that promise.
        """
        if message.type != "text" or not message.text:
            return None
        if state in IN_FLIGHT_STATES:
            return None
        if detect_injection(message.text):
            return None
        return await self._interpret_turn(
            message.text, history, state, tenant_slug, conversation_id
        )

    async def _interpret_turn(
        self,
        text: str,
        history: list[dict],
        state: ConversationState,
        tenant_slug: str,
        conversation_id: uuid.UUID,
    ) -> TurnProposal | None:
        """One `interpret_turn` call, logged as `turn.proposal` with digit
        runs masked.

        Returns None — never raises, never derives — when the interpreter is
        not wired or the call fails: every route below still stands on the
        deterministic extractors that carried them before this existed.
        """
        tenant_config = self._tenants_by_slug.get(tenant_slug)
        if self._llm is None or tenant_config is None:
            return None
        try:
            proposal = await self._llm.interpret_turn(
                build_turn_prompt(tenant_config, state),
                history,
                text,
                conversation_id=str(conversation_id),
                tenant_id=tenant_config.id,
            )
        except Exception as exc:  # noqa: BLE001 — reading a turn must never become a new way to fail the patient
            log.warning(
                "turn.interpret_failed", conversation_id=str(conversation_id), error=str(exc)
            )
            return None
        log.info(
            "turn.proposal",
            conversation_id=str(conversation_id),
            state=state.value,
            **proposal.masked_fields(),
        )
        return proposal

    async def _capture_turn(
        self,
        message: InboundMessage,
        state: ConversationState,
        context: dict,
        proposal: TurnProposal | None,
        tenant_slug: str,
        conversation_id: uuid.UUID,
    ) -> _TurnCapture:
        """Write everything this turn safely says onto the scratchpad.

        The rule the mostrador is built on: the desk hears the whole message,
        not only the answer to its own question. A sede named while we ask for
        the DNI is written down, and the sede question is never asked.

        What is *not* captured, and why:

        - Non-text turns. The photo has its own path (`_route_extraction`
          writes what the order says, as `from_order`).
        - `IN_FLIGHT_STATES`. Nothing is interpreted there (ADR 0030), and the
          extraction outcome carries a context snapshot taken before the turn
          — writing here would be overwritten by it anyway.
        - Injection attempts. ADR 0008 keeps them away from every model; text
          written to change our behaviour is not the patient telling us a fact
          about themselves either.

        Never raises. A capture failure costs a question, so it must not cost
        the turn (AGENTS.md principle 3).
        """
        empty = _TurnCapture(scratchpad=load_scratchpad(context))
        if message.type != "text" or not message.text:
            return empty
        if state in IN_FLIGHT_STATES or detect_injection(message.text):
            return empty
        try:
            return await self._capture_facts(
                message.text, state, context, proposal, tenant_slug, conversation_id
            )
        except Exception as exc:  # noqa: BLE001 — remembering a fact must never be a new way to fail
            log.warning(
                "scratchpad.capture_failed", conversation_id=str(conversation_id), error=str(exc)
            )
            return empty

    async def _capture_facts(
        self,
        text: str,
        state: ConversationState,
        context: dict,
        proposal: TurnProposal | None,
        tenant_slug: str,
        conversation_id: uuid.UUID,
    ) -> _TurnCapture:
        """The capture itself: validators over the interpreter's entities and
        the raw text, then one write per fact that survived."""
        scratchpad = load_scratchpad(context)
        entities = proposal.entities if proposal is not None else None
        correction = bool(entities.correction) if entities is not None else False
        changed: set[str] = set()

        def keep(field: str, value, *, read_raw: bool = False) -> None:
            source = self._fact_source(
                field,
                state,
                proposal,
                read_raw=read_raw,
                pending_question=context.get("pending_question"),
            )
            if scratchpad.record(field, value, source, correction=correction):
                changed.add(field)

        # Sede. The interpreter's mention when there is one; the raw message
        # only when there was no reading at all — second-guessing a model that
        # read the turn and saw no sede buys false positives, and a false sede
        # is a patient sent to the wrong branch.
        mention = entities.sede_mention if entities is not None else None
        read_raw = mention is None and proposal is None
        resolved = resolve_sede(mention if not read_raw else text, self._tenant_sedes(tenant_slug))
        if isinstance(resolved, SedeConfig):
            keep("sede", resolved.id, read_raw=read_raw)
        elif isinstance(resolved, Ambiguous):
            # "Wilde o Quilmes": still missing, and deliberately not guessed.
            log.info("scratchpad.sede_ambiguous", conversation_id=str(conversation_id))

        # DNI. The candidate says which number was offered as a document; the
        # raw text is where the evidence against it lives ("tel", "credencial").
        if entities is not None and entities.dni_candidate:
            keep("dni", validate_dni(text, candidate=entities.dni_candidate))
        elif entities is None:
            keep("dni", validate_dni(text), read_raw=True)

        if entities is not None:
            if entities.insurer_mention:
                entry = await self._coverage_entry(entities.insurer_mention)
                if entry is not None:
                    keep("insurer", entry.name)
            if entities.has_order is not None:
                keep("has_order", entities.has_order)
            if entities.particular is not None:
                keep("particular", entities.particular)
            # Categories and "no tengo orden" are slots/noise, not studies (ADR 0037).
            practices = claimed_practice_names(entities.practices)
            if practices:
                keep("practices", practices)

        if changed:
            log.info(
                "scratchpad.captured",
                conversation_id=str(conversation_id),
                state=state.value,
                changed=sorted(changed),
                **masked_fields(scratchpad),
            )
        return _TurnCapture(scratchpad=scratchpad, changed=frozenset(changed))

    @staticmethod
    def _fact_source(
        field: str,
        state: ConversationState,
        proposal: TurnProposal | None,
        *,
        read_raw: bool = False,
        pending_question: str | None = None,
    ) -> FactSource:
        """How much a fact heard in this turn is worth.

        `stated` when the patient answered the question that was on the table,
        corrected something, or said it outright. `inferred` when it only
        appeared inside a question of theirs, or when nobody read the turn and
        all we have is a keyword sitting in the raw text. The difference is one
        yes/no later, never a re-ask.
        """
        if pending_question and pending_question == _QUESTION_PENDING.get(field):
            return FactSource.STATED
        if proposal is None or read_raw:
            return FactSource.INFERRED
        if proposal.entities.correction:
            return FactSource.STATED
        return FactSource.INFERRED if proposal.intent in _FAQ_INTENTS else FactSource.STATED

    async def _coverage_entry(self, mention: str) -> CoverageEntry | None:
        """One coverage-sheet entry for a name the patient used, or None when
        it is unknown, ambiguous, or the sheet cannot be read right now.

        Best-effort on purpose: this only ever decides whether a question can
        be skipped. The coverage that reaches the gates is still settled by
        `_settle_coverage`, against the sheet, in the same turn as the write.
        """
        if self._knowledge is None:
            return None
        try:
            entries = await self._knowledge.list_coverage()
        except Exception as exc:  # noqa: BLE001 — Sheets down is not a reason to lose the turn
            log.warning("scratchpad.coverage_unavailable", error=str(exc))
            return None
        return resolve_insurer(entries, mention)

    def _is_reset_command(self, message: InboundMessage) -> bool:
        if not self._reset_command_enabled or message.type != "text":
            return False
        return (message.text or "").strip().lower() == RESET_COMMAND

    async def _reset(self, conversation_id: uuid.UUID) -> ResetCounts:
        """Purge the conversation in its own transaction. The advisory lock and
        the confirmation reply are handled by the reset service."""
        async with self._sessionmaker() as session, session.begin():
            return await reset_conversation(session, conversation_id)

    async def _apply_decision(
        self,
        conversation_id: uuid.UUID,
        decision: _Decision,
        logger,
        *,
        order_extraction: OrderExtraction | None = None,
        order_wa_message_id: str | None = None,
        mark_outbox_done: int | None = None,
        order_id: uuid.UUID | None = None,
        order_updates: dict | None = None,
        labwin_audit: dict | None = None,
    ) -> bool:
        """The transactional half of the pipeline: re-read state under the
        advisory lock, discard the reply if an operator intervened, otherwise
        apply context updates + transition + enqueue atomically.

        For the durable extraction outcome (F3.1) the same transaction also
        persists the order row (`order_extraction` + `order_wa_message_id`,
        create-or-reuse by message id) and marks the outbox item done
        (`mark_outbox_done`) — so a crash either leaves the item pending for a
        clean retry or has applied everything, never a half-applied outcome.

        For the write outcome (F3.3) it updates an existing order
        (`order_id` + `order_updates`: labwin_numero, status) and inserts the
        `labwin_writes` audit row (`labwin_audit`) in the same transaction.
        These record facts that already happened (the POST executed or was
        dry-run logged), so they commit even when an operator took over —
        only the patient-facing reply is discarded then.

        Transitions fail closed (ADR 0017): a target the FSM does not declare
        reachable from the current state derives to a human instead of skipping
        the state change and replying anyway. The reply and the decision's
        outbox items are dropped — a decision whose transition is invalid is a
        bug, and acting on half of it is what corrupts a conversation silently.

        Returns False when the reply was discarded (human owns the conversation,
        or the transition was blocked); the item is still marked done — the work
        ran, only the reply is skipped.
        """
        async with self._sessionmaker() as session, session.begin():
            await ConversationRepository(session).acquire_lock(conversation_id)
            conversation = await session.get(Conversation, conversation_id)
            current = ConversationState(conversation.state)

            if labwin_audit is not None:
                # Audit the external write (or dry-run log) before anything
                # else: it already happened, it must be recorded regardless of
                # who owns the conversation.
                session.add(LabwinWrite(**labwin_audit))
            if order_id is not None and order_updates:
                order = await session.get(Order, order_id)
                if order is not None:
                    for field, value in order_updates.items():
                        setattr(order, field, value)

            if current in HUMAN_STATES:
                # An operator intervened while we were deciding.
                logger.info("inbound.reply_discarded", state=current.value)
                if mark_outbox_done is not None:
                    item = await session.get(OutboxItem, mark_outbox_done)
                    if item is not None:
                        await OutboxRepository(session).mark_done(item)
                return False

            order = None
            if order_extraction is not None and order_wa_message_id is not None:
                order = await OrderRepository(session).create_or_reuse(
                    conversation_id,
                    order_wa_message_id,
                    order_extraction.model_dump(),
                )
            if decision.synthetic_extraction is not None and order is None:
                wa_id = order_wa_message_id or (
                    f"sin-orden:{(decision.request.id if decision.request and decision.request.id else conversation_id)}"
                )
                order = await OrderRepository(session).create_or_reuse(
                    conversation_id, str(wa_id), decision.synthetic_extraction
                )
            if decision.order_validated_data is not None:
                # Attach the gate outcome (validated data) to the order in the
                # same transaction — whether the order was just created here or
                # already exists (coverage settled on a later message).
                if order is None:
                    order = await OrderRepository(session).latest_for_conversation(conversation_id)
                if order is not None:
                    order.validated_data = decision.order_validated_data

            if decision.context_updates:
                merged = dict(conversation.context or {})
                merged.update(decision.context_updates)
                conversation.context = merged

            disallowed_acts = [
                type(act).__name__ for act in decision.acts if not act_allowed(current, act)
            ]
            blocked = not decision.derive and (
                bool(disallowed_acts)
                or (
                    decision.target_state is not None
                    and decision.target_state != current
                    and not can_transition(current, decision.target_state)
                )
            )
            if decision.derive or blocked:
                if blocked:
                    # Fail closed: an edge the FSM does not declare, or an act
                    # the status does not allow, is a bug — never a half-applied
                    # decision (ADR 0017 / ADR 0034).
                    logger.warning(
                        "inbound.invalid_transition",
                        from_state=current.value,
                        to_state=(
                            decision.target_state.value
                            if decision.target_state is not None
                            else None
                        ),
                        disallowed_acts=disallowed_acts or None,
                    )
                    reason = (
                        f"disallowed act in {current.value}: {disallowed_acts}"
                        if disallowed_acts
                        else (
                            f"invalid transition {current.value} -> {decision.target_state.value}"
                        )
                    )
                    await derive_to_human(session, conversation, reason=reason)
                elif decision.reply_body is not None:
                    # The decision carries its own copy (e.g. the coverage
                    # report already says a human takes over): enqueue it and
                    # derive without the fixed handoff notice.
                    await enqueue_reply(session, conversation, decision.reply_body)
                    await derive_to_human(
                        session, conversation, reason=decision.reason, notify=False
                    )
                else:
                    await derive_to_human(session, conversation, reason=decision.reason)
            else:
                if decision.target_state is not None and decision.target_state != current:
                    await ConversationRepository(session).set_state(
                        conversation, decision.target_state.value
                    )
                if decision.reply_body is not None:
                    await enqueue_reply(session, conversation, decision.reply_body)
            if decision.request is not None and decision.request.kind is not None:
                if order is not None:
                    decision.request.order_id = order.id
                if decision.derive or blocked:
                    decision.request.status = RequestStatus.HUMAN
                await RequestRepository(session).upsert(
                    decision.request,
                    conversation_id=conversation_id,
                    tenant_id=conversation.tenant_id,
                )
            if not blocked:
                # A blocked decision is not trusted enough to fan out its
                # effects: enqueuing e.g. the extraction pipeline would burn a
                # vision call whose outcome a derived conversation discards.
                for outbox_type, outbox_payload in decision.outbox_items:
                    payload = dict(outbox_payload)
                    if (
                        outbox_type == OUTBOX_TYPE_LABWIN_CREATE
                        and not payload.get("order_id")
                        and order is not None
                    ):
                        payload["order_id"] = str(order.id)
                    await OutboxRepository(session).enqueue(outbox_type, payload)
            if mark_outbox_done is not None:
                item = await session.get(OutboxItem, mark_outbox_done)
                if item is not None:
                    await OutboxRepository(session).mark_done(item)
            logger.info(
                "inbound.replied",
                derived=decision.derive or blocked,
                state=ConversationState(conversation.state).value,
            )
        return not blocked

    async def _decide(
        self,
        message: InboundMessage,
        state: ConversationState,
        history: list[dict],
        context: dict,
        tenant_slug: str,
        conversation_id: uuid.UUID,
        proposal: TurnProposal | None = None,
        capture: "_TurnCapture | None" = None,
    ) -> _Decision:
        """Gather inputs, run `decide()`, render the acts. Never raises.

        Policy lives in `app.services.turn.decide` (ADR 0033). This method
        is the I/O wrapper: fetch coverage and gate tables, read the stored
        order, phrase the acts, map effects onto outbox items.
        """
        if message.type == "text" and message.text:
            injected = detect_injection(message.text)
            if injected:
                log.warning("security.injection_detected", category=injected)
        try:
            return await self._run_policy(
                message_type=message.type,
                state=state,
                context=context,
                tenant_slug=tenant_slug,
                conversation_id=conversation_id,
                proposal=proposal,
                capture=capture,
                text=message.text,
                media_id=message.media_id,
                wa_message_id=message.wa_message_id,
                history=history,
            )
        except Exception as exc:  # noqa: BLE001 — universal safety net
            log.warning(
                "inbound.decide_failed", conversation_id=str(conversation_id), error=str(exc)
            )
            return _Decision(reply_body=None, derive=True, reason=f"decide failed: {exc}")

    async def _run_policy(
        self,
        *,
        message_type: str,
        state: ConversationState,
        context: dict,
        tenant_slug: str,
        conversation_id: uuid.UUID,
        proposal: TurnProposal | None,
        capture: "_TurnCapture | None",
        text: str | None,
        media_id: str | None,
        wa_message_id: str,
        history: list[dict],
        extraction: OrderExtraction | None = None,
        insurer_match: InsurerMatch | None = None,
        write_ok: bool | None = None,
        protocol_number: str | None = None,
    ) -> _Decision:
        knowledge = await self._load_knowledge(tenant_slug, conversation_id, extraction)
        gates = await self._load_gates(tenant_slug)
        order_id = None
        if extraction is None and message_type in ("text", "write_outcome"):
            extraction = await self._latest_extraction(conversation_id)
        stored_id = await self._latest_order_id(conversation_id)
        if stored_id is not None:
            order_id = str(stored_id)
        facts = capture.scratchpad if capture is not None else load_scratchpad(context)
        changed = capture.changed if capture is not None else frozenset()
        request = await self._latest_request(conversation_id, context)
        form = TurnForm(
            state=state,
            context=context,
            message_type=message_type,
            text=text,
            media_id=media_id,
            tenant_slug=tenant_slug,
            conversation_id=str(conversation_id),
            proposal=proposal,
            facts=facts,
            facts_changed=changed,
            request=request,
            extraction=extraction,
            insurer_match=insurer_match,
            order_id=order_id,
            write_ok=write_ok,
            protocol_number=protocol_number,
            first_touch=is_first_touch(state, message_type, history),
        )
        policy = decide(proposal, form, knowledge, gates)
        if (
            message_type == "image"
            and state == ConversationState.EXTRACTING
            and "enqueue_extract" not in policy.effects
        ):
            log.info(
                "inbound.extracting_photo_ignored",
                conversation_id=str(conversation_id),
                wa_message_id=wa_message_id,
            )
        tenant = self._tenants_by_slug.get(tenant_slug)
        if any(isinstance(act, Refuse) and act.kind == "injection" for act in policy.acts):
            reply = SECURITY_REPLY
        else:
            reply = await render(
                policy.acts,
                tenant,
                llm=self._llm,
                history=history,
                conversation_id=str(conversation_id),
                brief=policy.brief,
            )
            if not (reply or "").strip():
                policy = replace(
                    policy,
                    derive=True,
                    reason=policy.reason or "compose_reply empty",
                )
                reply = ""
        decision = await self._to_inbound_decision(
            policy,
            reply,
            tenant_slug=tenant_slug,
            conversation_id=conversation_id,
            wa_message_id=wa_message_id,
            media_id=media_id,
            context=context,
            order_id=order_id,
        )
        return decision

    async def _load_knowledge(
        self,
        tenant_slug: str,
        conversation_id: uuid.UUID,
        extraction: OrderExtraction | None,
    ) -> Knowledge:
        tenant = self._tenants_by_slug.get(tenant_slug)
        coverage: tuple = ()
        coverage_unavailable = False
        if self._knowledge is not None:
            try:
                coverage = tuple(await self._knowledge.list_coverage())
            except Exception as exc:  # noqa: BLE001 — Sheets down is a fact, not a crash
                log.warning("inbound.coverage_unavailable", error=str(exc))
                coverage_unavailable = True
        preparation = await self._preparation_for(conversation_id, extraction)
        return Knowledge(
            tenant=tenant,
            coverage=coverage,
            coverage_unavailable=coverage_unavailable,
            write_path_wired=self._write_order is not None,
            extraction_wired=self._extraction is not None,
            preparation=preparation,
        )

    async def _load_gates(self, tenant_slug: str) -> Gates:
        """Fetch LabWin tables once per turn. `decide()` runs the gates
        itself (they are pure); this is the only I/O."""
        if self._gates_reader is None:
            return Gates(tables=None, unavailable=False, report_only=self._gates_report_only)
        try:
            tables = await self._gates_reader(tenant_slug)
        except Exception as exc:  # noqa: BLE001 — any reader failure is an unavailable gate
            log.warning("gates.reader_failed", tenant_slug=tenant_slug, error=str(exc))
            return Gates(tables=None, unavailable=True, report_only=self._gates_report_only)
        if tables is None or not tables.usable():
            log.warning(
                "gates.tables_empty" if tables is not None else "gates.unavailable",
                tenant_slug=tenant_slug,
            )
            return Gates(tables=None, unavailable=True, report_only=self._gates_report_only)
        return Gates(tables=tables, unavailable=False, report_only=self._gates_report_only)

    async def _to_inbound_decision(
        self,
        policy: PolicyDecision,
        reply: str,
        *,
        tenant_slug: str,
        conversation_id: uuid.UUID,
        wa_message_id: str,
        media_id: str | None,
        context: dict,
        order_id: str | None,
    ) -> _Decision:
        outbox_items: list[tuple[str, dict]] = []
        if "enqueue_extract" in policy.effects and media_id:
            outbox_items.append(
                (
                    OUTBOX_TYPE_ORDER_EXTRACT,
                    {
                        "tenant_slug": tenant_slug,
                        "conversation_id": str(conversation_id),
                        "wa_message_id": wa_message_id,
                        "media_id": media_id,
                        "context": context,
                    },
                )
            )
        if "enqueue_write" in policy.effects:
            sede_id = policy.context_updates.get("order_sede_id") or context.get("order_sede_id")
            if sede_id:
                outbox_items.append(
                    (
                        OUTBOX_TYPE_LABWIN_CREATE,
                        {
                            "tenant_slug": tenant_slug,
                            "conversation_id": str(conversation_id),
                            "order_id": order_id,
                            "sede_id": sede_id,
                        },
                    )
                )
        updates = dict(policy.context_updates)
        if policy.request is not None and policy.request.kind is not None:
            updates[REQUEST_CONTEXT_KEY] = policy.request.as_snapshot()
        dni = updates.get("order_document_number")
        sede_id = updates.get("order_sede_id") or context.get("order_sede_id")
        if dni and sede_id and "order_patient_status" not in updates:
            updates["order_patient_status"] = await self._patient_status(
                tenant_slug, sede_id, str(dni)
            )
        return _Decision(
            reply_body=reply or None,
            target_state=policy.state_target,
            derive=policy.derive,
            reason=policy.reason,
            context_updates=updates,
            outbox_items=outbox_items,
            order_validated_data=policy.order_validated_data,
            acts=policy.acts,
            request=policy.request,
            synthetic_extraction=policy.synthetic_extraction,
        )

    # -- post-extraction flow (F2.5, durable since F3.1) ----------------------

    async def process_order_extraction(self, payload: dict, *, outbox_item_id: int) -> bool:
        """Durable handler for the `order_extract` outbox item, invoked by the
        worker *outside* its claim transaction. Runs phase A (download → bucket
        → vision), routes the outcome, then applies it in a transaction that
        atomically persists the order row, transitions state, enqueues the
        reply and marks the outbox item done. Never raises: any pipeline
        failure derives with a fixed message. Returns False when the reply was
        discarded (an operator took over while the pipeline ran)."""
        tenant_slug = payload["tenant_slug"]
        conversation_id = uuid.UUID(payload["conversation_id"])
        wa_message_id = payload["wa_message_id"]
        media_id = payload["media_id"]
        context = payload.get("context") or {}
        logger = log.bind(
            conversation_id=str(conversation_id),
            wa_message_id=wa_message_id,
            outbox_id=outbox_item_id,
        )

        extraction: OrderExtraction | None = None
        try:
            if self._extraction is None:
                raise RuntimeError("extraction service not configured")
            extraction = await self._extraction.extract_photo(
                tenant_slug=tenant_slug,
                conversation_id=conversation_id,
                wa_message_id=wa_message_id,
                media_id=media_id,
            )
            match = await self._match_extracted_insurer(extraction)
            decision = await self._route_extraction(
                extraction, match, context, tenant_slug, conversation_id
            )
        except Exception as exc:  # noqa: BLE001 — universal safety net (AGENTS.md principle 3)
            logger.warning("extraction.failed", error=str(exc))
            decision = await self._run_policy(
                message_type="extraction_outcome",
                state=ConversationState.EXTRACTING,
                context=context,
                tenant_slug=tenant_slug,
                conversation_id=conversation_id,
                proposal=None,
                capture=None,
                text=None,
                media_id=media_id,
                wa_message_id=wa_message_id,
                history=[],
                extraction=None,
            )
            decision = replace(decision, reason=f"order pipeline failed: {exc}")
        return await self._apply_decision(
            conversation_id,
            decision,
            logger,
            order_extraction=extraction,
            order_wa_message_id=wa_message_id,
            mark_outbox_done=outbox_item_id,
        )

    async def process_labwin_create(
        self,
        payload: dict,
        *,
        outbox_item_id: int,
        dry_run: bool,
        attempts: int = 0,
        max_attempts: int = 1,
    ) -> bool:
        """Durable handler for the `labwin_create_order` outbox item, invoked by
        the worker *outside* its claim transaction (F3.3, ADR 0011 shape). It
        builds the intake payload from the stored order, executes the write
        (or logs it in dry-run), and applies the outcome atomically: audit in
        `labwin_writes`, `orders.labwin_numero` + status, FSM → DONE,
        patient-facing reply, and mark the item done.

        Failure semantics follow the roadmap: no blind retry — a retryable
        LabWin error with attempts remaining re-raises so the outbox backs off
        and retries, and the retry goes through verify-then-create (no
        duplicate). Any permanent failure, or the last attempt, derives to a
        human with a fixed message (AGENTS.md principle 3) and the item is finished."""
        tenant_slug = payload["tenant_slug"]
        conversation_id = uuid.UUID(payload["conversation_id"])
        raw_order_id = payload.get("order_id")
        sede_id = payload["sede_id"]
        logger = log.bind(
            conversation_id=str(conversation_id),
            order_id=str(raw_order_id) if raw_order_id else None,
            outbox_id=outbox_item_id,
        )

        async with self._sessionmaker() as session:
            if raw_order_id:
                order = await session.get(Order, uuid.UUID(str(raw_order_id)))
            else:
                order = await OrderRepository(session).latest_for_conversation(conversation_id)
            conversation = await session.get(Conversation, conversation_id)
            sede = await TenantRepository(session).get_sede(tenant_slug, sede_id)
            request_row = await RequestRepository(session).latest_for_conversation(conversation_id)
        include_doctor = not (
            request_row is not None and request_row.kind == RequestKind.ESTUDIO_SIN_ORDEN.value
        )
        if order is None or conversation is None or sede is None or not order.extraction:
            # Nothing to write: fail the item and derive — a patient must not
            # be stranded waiting on a write that can never run.
            logger.warning("labwin_create.missing_references")
            decision = await self._write_outcome_decision(
                tenant_slug=tenant_slug,
                conversation_id=conversation_id,
                context={},
                write_ok=False,
            )
            decision = replace(decision, reason="order, conversation or sede not found for write")
            return await self._apply_decision(
                conversation_id, decision, logger, mark_outbox_done=outbox_item_id
            )

        try:
            extraction = OrderExtraction.model_validate(order.extraction)
        except Exception as exc:  # noqa: BLE001 — stored data should validate
            logger.warning("labwin_create.invalid_extraction", error=str(exc))
            decision = await self._write_outcome_decision(
                tenant_slug=tenant_slug,
                conversation_id=conversation_id,
                context=dict(conversation.context or {}),
                write_ok=False,
            )
            decision = replace(decision, reason=f"stored extraction invalid: {exc}")
            return await self._apply_decision(
                conversation_id, decision, logger, mark_outbox_done=outbox_item_id
            )

        context = dict(conversation.context or {})
        payload_body = build_pacientes_payload(
            extraction=extraction,
            validated_data=order.validated_data or {},
            context=context,
            wa_phone=conversation.wa_phone,
            include_doctor=include_doctor,
        )
        tipo_doc = "0"  # DNI — the only document type the flow collects.
        hclin = context.get("order_document_number") or extraction.document_number

        if dry_run:
            # AGENTS.md principle 7: external writes are logged, not executed, outside
            # production. Audit as dry_run; reply the closing without a number.
            audit = {
                "order_id": order.id,
                "sede_id": sede.id,
                "endpoint": "/Pacientes",
                "payload": payload_body,
                "response": None,
                "status_code": None,
                "status": "dry_run",
            }
            decision = await self._write_outcome_decision(
                tenant_slug=tenant_slug,
                conversation_id=conversation_id,
                context=context,
                write_ok=None,
                extraction=extraction,
            )
            return await self._apply_decision(
                conversation_id,
                decision,
                logger,
                order_id=order.id,
                order_updates={"status": OrderStatus.CONFIRMED.value},
                labwin_audit=audit,
                mark_outbox_done=outbox_item_id,
            )

        response: dict | None = None
        try:
            if self._write_order is None:
                raise RuntimeError("write_order not configured")
            # `attempts` decides whether the provider verifies before creating:
            # only a retry may reuse an existing protocol (ADR 0018).
            response = await self._write_order(
                tenant_slug, sede_id, payload_body, tipo_doc, hclin, attempts
            )
        except LabWinError as exc:
            logger.warning("labwin_create.failed", error=str(exc), retryable=exc.retryable)
            if exc.retryable and attempts + 1 < max_attempts:
                # Transient (network/5xx): back off and retry; the retry
                # verifies existence first, so it can never duplicate.
                raise
            audit = {
                "order_id": order.id,
                "sede_id": sede.id,
                "endpoint": "/Pacientes",
                "payload": payload_body,
                "response": None,
                "status_code": None,
                "status": "failed",
            }
            decision = await self._write_outcome_decision(
                tenant_slug=tenant_slug,
                conversation_id=conversation_id,
                context=context,
                write_ok=False,
                extraction=extraction,
            )
            decision = replace(decision, reason=f"labwin create order failed: {exc}")
            return await self._apply_decision(
                conversation_id,
                decision,
                logger,
                order_id=order.id,
                order_updates={"status": OrderStatus.FAILED.value},
                labwin_audit=audit,
                mark_outbox_done=outbox_item_id,
            )
        except Exception as exc:  # noqa: BLE001 — universal safety net
            logger.warning("labwin_create.failed", error=str(exc))
            audit = {
                "order_id": order.id,
                "sede_id": sede.id,
                "endpoint": "/Pacientes",
                "payload": payload_body,
                "response": None,
                "status_code": None,
                "status": "failed",
            }
            decision = await self._write_outcome_decision(
                tenant_slug=tenant_slug,
                conversation_id=conversation_id,
                context=context,
                write_ok=False,
                extraction=extraction,
            )
            decision = replace(decision, reason=f"labwin create order failed: {exc}")
            return await self._apply_decision(
                conversation_id,
                decision,
                logger,
                order_id=order.id,
                order_updates={"status": OrderStatus.FAILED.value},
                labwin_audit=audit,
                mark_outbox_done=outbox_item_id,
            )

        numero = response.get("Numero")
        audit = {
            "order_id": order.id,
            "sede_id": sede.id,
            "endpoint": "/Pacientes",
            "payload": payload_body,
            "response": response,
            "status_code": 200,
            "status": "success",
        }
        decision = await self._write_outcome_decision(
            tenant_slug=tenant_slug,
            conversation_id=conversation_id,
            context=context,
            write_ok=True,
            protocol_number=numero,
            extraction=extraction,
        )
        return await self._apply_decision(
            conversation_id,
            decision,
            logger,
            order_id=order.id,
            order_updates={
                "status": OrderStatus.LOADED.value,
                "labwin_numero": numero,
                "labwin_sucursal": response.get("Sucursal"),
            },
            labwin_audit=audit,
            mark_outbox_done=outbox_item_id,
        )

    async def _match_extracted_insurer(self, extraction: OrderExtraction) -> InsurerMatch | None:
        """Match the verbatim insurer text against the coverage sheet. None
        when there is nothing to match (not an order, no insurer stated)."""
        insurer = (extraction.insurer_name or "").strip()
        if not extraction.is_medical_order or not insurer:
            return None
        if self._knowledge is None:
            raise RuntimeError("knowledge provider not configured")
        entries = await self._knowledge.list_coverage()
        return match_insurer(entries, insurer)

    async def _route_extraction(
        self,
        extraction: OrderExtraction,
        match: InsurerMatch | None,
        context: dict,
        tenant_slug: str,
        conversation_id: uuid.UUID,
    ) -> _Decision:
        """Merge what the photo said onto the scratchpad, then `decide()`.

        Identity is never recited here. A photo is a read when it is a medical
        order with at least one practice (ADR 0024). Unreadable photos skip
        the paper so a retake does not remember a non-order.
        """
        written: dict = {}
        facts = load_scratchpad(context)
        if not extraction_needs_retake(extraction):
            facts.record(
                "dni", _extract_dni(extraction.document_number or ""), FactSource.FROM_ORDER
            )
            facts.record(
                "practices",
                [p.name.strip() for p in extraction.practices if p.name and p.name.strip()],
                FactSource.FROM_ORDER,
            )
            facts.record("has_order", True, FactSource.FROM_ORDER)
            written = {SCRATCHPAD_KEY: facts.as_context()}
        merged = _merged(context, written)
        decision = await self._run_policy(
            message_type="extraction_outcome",
            state=ConversationState.EXTRACTING,
            context=merged,
            tenant_slug=tenant_slug,
            conversation_id=conversation_id,
            proposal=None,
            capture=_TurnCapture(scratchpad=facts),
            text=None,
            media_id=None,
            wa_message_id="",
            history=[],
            extraction=extraction,
            insurer_match=match,
        )
        return replace(decision, context_updates={**written, **decision.context_updates})

    async def _write_outcome_decision(
        self,
        *,
        tenant_slug: str,
        conversation_id: uuid.UUID,
        context: dict,
        write_ok: bool | None,
        protocol_number: str | None = None,
        extraction: OrderExtraction | None = None,
    ) -> _Decision:
        return await self._run_policy(
            message_type="write_outcome",
            state=ConversationState.WRITING,
            context=context,
            tenant_slug=tenant_slug,
            conversation_id=conversation_id,
            proposal=None,
            capture=None,
            text=None,
            media_id=None,
            wa_message_id="",
            history=[],
            extraction=extraction,
            write_ok=write_ok,
            protocol_number=protocol_number,
        )

    async def _latest_extraction(self, conversation_id: uuid.UUID) -> OrderExtraction | None:
        """The raw extraction of the most recent order of a conversation."""
        async with self._sessionmaker() as session:
            order = await OrderRepository(session).latest_for_conversation(conversation_id)
        if order is None or not order.extraction:
            return None
        try:
            return OrderExtraction.model_validate(order.extraction)
        except Exception:  # noqa: BLE001 — stored data should validate; treat as absent
            return None

    async def _latest_order_id(self, conversation_id: uuid.UUID) -> uuid.UUID | None:
        """The id of the most recent order of a conversation, or None."""
        async with self._sessionmaker() as session:
            order = await OrderRepository(session).latest_for_conversation(conversation_id)
        return order.id if order is not None else None

    async def _latest_request(self, conversation_id, context: dict | None) -> RequestForm:
        """The open request, from the table or from the in-memory context
        carry replay uses (no session)."""
        carried = load_request((context or {}).get(REQUEST_CONTEXT_KEY))
        try:
            async with self._sessionmaker() as session:
                repo = RequestRepository(session)
                row = await repo.get_open(conversation_id)
                if row is None:
                    row = await repo.latest_for_conversation(conversation_id)
                form = repo.to_form(row)
        except Exception:  # noqa: BLE001 — replay has no session; a failed read is an empty paper
            return carried
        return form if form.kind is not None else carried

    async def _preparation_for(
        self,
        conversation_id: uuid.UUID | None,
        extraction: OrderExtraction | None = None,
    ) -> str | None:
        """How the patient has to come, for the practices in their order.

        All or nothing: if a single practice does not resolve against the
        studies sheet, this says nothing. A partial answer reads as complete,
        and the study it leaves out may be the one needing the longest fast —
        the whole reason the agent used to deflect this question instead of
        answering it.
        """
        if self._knowledge is None:
            return None
        if extraction is None:
            if conversation_id is None:
                return None
            extraction = await self._latest_extraction(conversation_id)
        if extraction is None or not extraction.practices:
            return None
        try:
            entries = []
            for practice in extraction.practices:
                entry = None
                if practice.abbreviation:
                    entry = await self._knowledge.get_study(practice.abbreviation)
                if entry is None:
                    entry = await self._knowledge.get_study(practice.name)
                if entry is None:
                    log.info("preparation.unresolved_practice", practice=practice.name)
                    return None
                entries.append(entry)
        except Exception as exc:  # noqa: BLE001 — an extra is never worth a failure
            log.warning("preparation.unavailable", error=repr(exc))
            return None
        return preparation_note(entries)

    async def _patient_status(self, tenant_slug: str, sede_id, dni: str) -> str:
        """'ok' patient exists in LabWin, 'new' they don't, 'unavailable' the
        lookup couldn't run (F2 reads are best-effort — never block the flow)."""
        if self._patient_lookup is not None:
            return self._patient_lookup(tenant_slug, sede_id, dni)
        sede = self._sede(tenant_slug, sede_id)
        if sede is None or not sede.labwin_base_url:
            return "unavailable"
        provider = LabWinProvider(sede.labwin_base_url, sede.labwin_bearer_token)
        try:
            exists = await provider.find_patient("0", dni)
        except Exception as exc:  # noqa: BLE001 — documented best-effort, so catch everything
            # Narrowed to LabWinError until a TypeError from the client walked
            # straight past it and hung the conversation. "Never blocks the
            # flow" has to mean any failure, not the ones we predicted.
            log.warning("labwin.lookup_failed", sede=sede.id, error=repr(exc))
            return "unavailable"
        return "ok" if exists else "new"

    # -- tenant helpers -------------------------------------------------------

    def _tenant_sedes(self, tenant_slug: str) -> list[SedeConfig]:
        tenant = self._tenants_by_slug.get(tenant_slug)
        return list(tenant.sedes) if tenant else []

    def _sede(self, tenant_slug: str, sede_id) -> SedeConfig | None:
        tenant = self._tenants_by_slug.get(tenant_slug)
        return tenant.get_sede(sede_id) if tenant else None
