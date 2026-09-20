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
chain — name, stamp and diagnosis are never recited; the practice list is
shown at confirmation (ADR 0025). Each step asks only what is needed to
move forward:

    coverage (or ask) → sede (if undefined) → dni (if the order lacks it,
    validated against LabWin) → closing ("acercate a [sede]").

Structural guarantee: every accepted message produces either a reply or a
derivation-with-reply. Any failure while deciding — LLMError,
KnowledgeUnavailable, ExtractionError, anything — degrades to
DERIVADO_HUMANO with a fixed message; no input leaves a patient without an
answer (F1 exit criterion). Transitions are part of that guarantee: a target
the FSM does not declare reachable derives too, rather than replying from a
state that never moved (ADR 0017). `ROUTER_ROUTES` below declares every
transition this module emits, and the app refuses to boot if the FSM table
disagrees.

The LLM proposes, this service disposes: intents, insurer mentions and the
raw extraction coming back from the models are inputs to deterministic code;
coverage conditions are quoted verbatim from the sheet, appended by code,
never rewritten.

Since ADR 0030 every patient text turn is also read once into a `TurnProposal`
(`interpret_turn`) before the routing below runs. It is logged on every turn
so the interpreter can be judged on real traffic, and the only thing it
changes today is the sin-orden turn: it vetoes the photo invite and tells the
Haiku prompt what it read, while the derivation stays with the deterministic
phrase list. Jev sees the same turn in the background and still only writes a
log line, now with the agreement between the two labels on it.

Since ADR 0032 those entities are also *kept*. Every text turn runs through
`services/validators.py` and whatever survives is written to the scratchpad
(`app/domain/scratchpad.py`, stored under `context["scratchpad"]`), with the
source it came from. The questions the flow asks — coverage, sede, DNI —
consult it first: something `stated` fills the slot and the question is
skipped, something `inferred` fills it and is confirmed with a yes/no in the
state that used to ask it openly. No new states, no new router edges.

Since ADR 0033 the router no longer writes the patient sentence itself. A
text turn is interpret → validate/merge → `services.turn.decide()` (pure
policy, a list of `DialogueAct`) → `services.render.render()` (templates, or
Haiku only for FAQ prose) → `_apply_decision`. Photo and outbox outcomes
(`_route_extraction`, `process_labwin_create`) go through the same `decide()`
for what the patient hears. Wizard state names stay.
"""

import asyncio
import uuid
from dataclasses import dataclass, field, replace

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.conversation import ConversationState, can_transition
from app.domain.order import OrderExtraction, OrderStatus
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
from app.prompts.deviation import build_deviation_prompt
from app.prompts.turn import build_turn_prompt
from app.providers.knowledge import CoverageEntry
from app.providers.labwin import LabWinError, LabWinProvider
from app.providers.whatsapp import InboundMessage
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import MessageRepository
from app.repositories.orders import OrderRepository
from app.repositories.outbox import (
    OUTBOX_TYPE_ORDER_EXTRACT,
    OutboxRepository,
)
from app.repositories.tenants import TenantRepository
from app.services.coverage import InsurerMatch, match_insurer
from app.services.gates import GatesReport, GatesUnavailable, run_gates
from app.services.handoff import derive_to_human, enqueue_reply
from app.services.intake import build_pacientes_payload
from app.services.preparation import preparation_note
from app.services.render import (
    ORDER_INVITE_REPLY,
    render,
)
from app.services.reset import ResetCounts, reset_conversation
from app.services.security import SECURITY_REPLY, detect_injection
from app.services.turn import (
    DeviationVerdict,
    TurnInput,
    TurnKind,
    TurnKnowledge,
    decide,
    dni_in_play,
    extract_dni,
    match_sede,
    resolved_coverage_entry,
    should_classify_deviation,
    unpack_effects,
)
from app.services.validators import Ambiguous, resolve_insurer, resolve_sede, validate_dni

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
LLM_STATES = frozenset(
    {ConversationState.INICIO, ConversationState.CONSULTA_GENERAL, ConversationState.CONFIRMADA}
)
# Work is already running for this conversation (vision, or the LabWin write)
# and its outcome will arrive from the outbox worker. A text turn here gets a
# fixed acknowledgement whatever it says, so interpreting it would buy nothing
# and only add latency for a patient who is already waiting (ADR 0030).
IN_FLIGHT_STATES = frozenset({ConversationState.EXTRAYENDO, ConversationState.CARGANDO_LABWIN})

# Reserved for F4 (payments): no route below reaches them, so they are excluded
# from the source sets rather than declared with speculative edges.
_UNWIRED_STATES = frozenset({ConversationState.ESPERANDO_PAGO, ConversationState.PAGO_CONFIRMADO})
# A photo is routed before any state check, so it can land in any state the
# pipeline still owns (HUMAN_STATES return earlier and never reach a decision).
_PHOTO_SOURCES = frozenset(ConversationState) - HUMAN_STATES - _UNWIRED_STATES

# Every (state a decision is applied in → target) this router can emit, and the
# reason it exists. `assert_router_edges_are_declared()` checks all of them
# against the FSM table at boot and refuses to start on a mismatch.
#
# This table exists because the router and app/domain/conversation.py drifted
# apart silently for two phases: seven routes — the main happy path among them —
# targeted states the FSM declared unreachable, and the transition was skipped
# while the reply went out anyway. Adding a `target_state` anywhere in this
# module means adding its route here (ADR 0017).
ROUTER_ROUTES: tuple[tuple[str, frozenset, frozenset], ...] = (
    (
        "photo ack: any inbound image starts the extraction pipeline",
        _PHOTO_SOURCES,
        frozenset({ConversationState.EXTRAYENDO}),
    ),
    (
        "order announcement invites the photo",
        frozenset({ConversationState.INICIO, ConversationState.CONSULTA_GENERAL}),
        frozenset({ConversationState.ESPERANDO_ORDEN}),
    ),
    (
        "general-query LLM turn",
        LLM_STATES | {ConversationState.ESPERANDO_ORDEN},
        frozenset({ConversationState.CONSULTA_GENERAL}),
    ),
    (
        "extraction outcome: retake, insurer ask, or the deterministic chain",
        frozenset({ConversationState.EXTRAYENDO}),
        frozenset(
            {
                ConversationState.CONSULTA_GENERAL,
                ConversationState.VERIFICANDO_COBERTURA,
                ConversationState.ELIGIENDO_SEDE,
                ConversationState.PIDIENDO_DATOS,
                # Returning patient: sede and DNI still in context, so the chain
                # skips both and asks the confirmation straight away.
                ConversationState.CONFIRMANDO_ALTA,
            }
        ),
    ),
    (
        "coverage answer settles and advances the chain",
        frozenset({ConversationState.VERIFICANDO_COBERTURA}),
        frozenset(
            {
                ConversationState.VERIFICANDO_COBERTURA,
                ConversationState.ELIGIENDO_SEDE,
                ConversationState.PIDIENDO_DATOS,
                ConversationState.CONFIRMANDO_ALTA,
                ConversationState.CONSULTA_GENERAL,
            }
        ),
    ),
    (
        "dni answer advances the chain",
        frozenset({ConversationState.PIDIENDO_DATOS}),
        frozenset(
            {
                ConversationState.PIDIENDO_DATOS,
                ConversationState.CONFIRMANDO_ALTA,
                ConversationState.CONSULTA_GENERAL,
            }
        ),
    ),
    (
        "sede answer advances the chain",
        frozenset({ConversationState.ELIGIENDO_SEDE}),
        frozenset(
            {
                ConversationState.ELIGIENDO_SEDE,
                ConversationState.PIDIENDO_DATOS,
                ConversationState.CONFIRMANDO_ALTA,
                ConversationState.CONSULTA_GENERAL,
            }
        ),
    ),
    (
        "write confirmation: yes charges the write, no offers a correction",
        frozenset({ConversationState.CONFIRMANDO_ALTA}),
        frozenset(
            {
                ConversationState.CONFIRMANDO_ALTA,
                ConversationState.CARGANDO_LABWIN,
                ConversationState.CORRIGIENDO_DATOS,
                ConversationState.CONSULTA_GENERAL,
            }
        ),
    ),
    (
        "correction pick sends the flow back to the field named",
        frozenset({ConversationState.CORRIGIENDO_DATOS}),
        frozenset(
            {
                ConversationState.CORRIGIENDO_DATOS,
                ConversationState.ELIGIENDO_SEDE,
                ConversationState.PIDIENDO_DATOS,
                ConversationState.CONSULTA_GENERAL,
            }
        ),
    ),
    (
        "labwin write outcome",
        frozenset({ConversationState.CARGANDO_LABWIN}),
        frozenset({ConversationState.CONFIRMADA}),
    ),
)


def undeclared_router_edges() -> list[tuple[str, ConversationState, ConversationState]]:
    """Routes this module can emit that the FSM table does not allow.

    Empty is the only healthy answer. Anything here would, at runtime, derive a
    patient mid-flow (ADR 0017) instead of doing what the route intends.
    """
    return [
        (label, source, target)
        for label, sources, targets in ROUTER_ROUTES
        for source in sorted(sources)
        for target in sorted(targets)
        if not can_transition(source, target)
    ]


def assert_router_edges_are_declared() -> None:
    """Boot gate: refuse to start when the router and the FSM table disagree.

    Loud at deploy time beats silent in a conversation. Called from
    `create_app`; a failure here means either the table is missing an edge or a
    route was added that should not exist.
    """
    undeclared = undeclared_router_edges()
    if undeclared:
        detail = ", ".join(
            f"{source.value} -> {target.value} ({label})" for label, source, target in undeclared
        )
        raise RuntimeError(f"router emits transitions the FSM does not declare: {detail}")


# Patient-facing copy lives in app/services/render.py (ADR 0033). Re-exported
# names that other modules (the replay metrics, the Jev shadow label) still
# import from here keep their old path so this phase does not churn them.
# `extract_dni` / `match_sede` are the same functions, now in turn.py.


def _extraction_needs_retake(extraction: OrderExtraction) -> bool:
    """Whether a successful vision call still failed the photo-read criterion.

    What matters on the order is the practices (ADR 0024). A usable read is a
    medical order with at least one extracted practice. Missing or illegible
    identity is not a retake: the staged flow already asks for insurer, sede
    and DNI when they are absent. Pipeline exceptions never reach here.
    """
    return not extraction.is_medical_order or not extraction.practices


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


def _merged(context: dict, updates: dict) -> dict:
    merged = dict(context)
    merged.update(updates)
    return merged


# Which state is *asking* for each scratchpad field. A value that arrives
# while the desk is waiting for it is an answer, and an answer is `stated`
# whatever else the interpreter made of the turn.
_QUESTION_STATE: dict[str, ConversationState] = {
    "sede": ConversationState.ELIGIENDO_SEDE,
    "dni": ConversationState.PIDIENDO_DATOS,
    "insurer": ConversationState.VERIFICANDO_COBERTURA,
    "particular": ConversationState.VERIFICANDO_COBERTURA,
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


def _decision_code_path(state: ConversationState, decision: "_Decision") -> str:
    """Best-effort label for what `_decide` actually did with this turn.

    Purely descriptive — computed *after* the decision, never read by it — so
    it can never affect the reply or the FSM. Used only by the Jev shadow log
    (`jev.shadow`) to compare against Jev's own label (increment 0, docs/adr/
    0029-jev-shadow-and-order-negation-veto.md)."""
    if decision.reply_body == SECURITY_REPLY:
        return "security_block"
    if decision.derive:
        return "derive"
    if decision.reply_body == ORDER_INVITE_REPLY:
        return "order_invite"
    if state in LLM_STATES | {ConversationState.ESPERANDO_ORDEN}:
        return "haiku_converse"
    if state == ConversationState.EXTRAYENDO:
        return "extraction_wait"
    if state == ConversationState.CARGANDO_LABWIN:
        return "labwin_write_wait"
    if state == ConversationState.VERIFICANDO_COBERTURA:
        return "coverage_answer"
    if state == ConversationState.PIDIENDO_DATOS:
        return "dni_answer"
    if state == ConversationState.ELIGIENDO_SEDE:
        return "sede_answer"
    if state == ConversationState.CONFIRMANDO_ALTA:
        return "confirmation_answer"
    if state == ConversationState.CORRIGIENDO_DATOS:
        return "correction_answer"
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

        # Anything this turn said that survives validation goes on the paper
        # before the routing reads it (ADR 0032), and is persisted with
        # whatever the decision below writes.
        capture = await self._capture_turn(
            message, state, context, proposal, tenant_slug, conversation_id
        )
        context = _merged(context, capture.context_updates)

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
                text=text,
                state=state,
                context=context,
                decision=decision,
                proposal=proposal,
            )
        )
        self._jev_tasks.add(task)
        task.add_done_callback(self._jev_tasks.discard)

    async def _jev_shadow(
        self,
        *,
        conversation_id: uuid.UUID,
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
        and returns None; nothing here can raise into the caller.

        Since ADR 0030 the line also carries the interpreter's own label and
        whether the two agree. That number is the point of running Jev in
        shadow at all: promoting it to anything else is a later decision, and
        this is the evidence it will be made on. `turn_intent` is null where
        there was no interpretation to compare against (interpreter not wired,
        an in-flight state, an injection attempt, or a failed call) — which is
        itself worth counting.
        """
        pending_slot = context.get("pending_question")
        result = await self._jev.classify_turn(
            message_text=text,
            state=state.value,
            pending_slot=pending_slot,
            conversation_id=str(conversation_id),
        )
        if result is None:
            return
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
            jev_no_order=result.no_order_probability,
            turn_intent=turn_intent,
            agrees=None if turn_intent is None else result.intent_choice == turn_intent,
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
            source = self._fact_source(field, state, proposal, read_raw=read_raw)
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
            practices = [name.strip() for name in entities.practices if name and name.strip()]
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
    ) -> FactSource:
        """How much a fact heard in this turn is worth.

        `stated` when the patient answered the question that was on the table,
        corrected something, or said it outright. `inferred` when it only
        appeared inside a question of theirs, or when nobody read the turn and
        all we have is a keyword sitting in the raw text. The difference is one
        yes/no later, never a re-ask.
        """
        if state == _QUESTION_STATE.get(field):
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
        `services.turn._settle_coverage`, against the sheet, in the same turn
        as the write.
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

            blocked = (
                not decision.derive
                and decision.target_state is not None
                and decision.target_state != current
                and not can_transition(current, decision.target_state)
            )
            if decision.derive or blocked:
                if blocked:
                    # Fail closed: an edge the FSM does not declare is a bug in
                    # the router or in the table, never a state change to skip.
                    # Sending the reply anyway would ask the patient a question
                    # the current state cannot answer, and the next message
                    # would route by a state that no longer matches what we
                    # asked — the conversation corrupts in silence. Deriving
                    # keeps the patient answered (AGENTS.md principle 3) and puts the
                    # case in front of an operator. See ADR 0017.
                    logger.warning(
                        "inbound.invalid_transition",
                        from_state=current.value,
                        to_state=decision.target_state.value,
                    )
                    await derive_to_human(
                        session,
                        conversation,
                        reason=(
                            f"invalid transition {current.value} -> {decision.target_state.value}"
                        ),
                    )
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
            if not blocked:
                # A blocked decision is not trusted enough to fan out its
                # effects: enqueuing e.g. the extraction pipeline would burn a
                # vision call whose outcome a derived conversation discards.
                for outbox_type, outbox_payload in decision.outbox_items:
                    await OutboxRepository(session).enqueue(outbox_type, outbox_payload)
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
        """Interpret is done; this gathers knowledge, calls `decide()`, renders.

        Never raises: any failure becomes a derivation so the patient always
        gets an answer. The model never chooses the act — `TurnProposal` is
        data, `decide()` is policy, `render()` is copy.
        """
        try:
            injected = None
            if message.type == "text" and message.text:
                injected = detect_injection(message.text)
                if injected:
                    log.warning("security.injection_detected", category=injected)
            kind = TurnKind.TEXT
            if message.type == "image":
                kind = TurnKind.IMAGE
            inp = TurnInput(
                kind=kind,
                state=state,
                context=context,
                tenant_slug=tenant_slug,
                conversation_id=str(conversation_id),
                text=message.text if message.type == "text" else None,
                media_id=message.media_id if message.type == "image" else None,
                proposal=proposal,
                stated_sede_now=capture.stated_now("sede") if capture is not None else None,
                injection_category=injected,
            )
            light = (
                kind is TurnKind.IMAGE
                or injected
                or message.type not in ("text", "image")
                or state in IN_FLIGHT_STATES
            )
            if light:
                kn = TurnKnowledge(
                    tenant=self._tenants_by_slug.get(tenant_slug),
                    extraction_wired=self._extraction is not None,
                    write_wired=self._write_order is not None,
                    gates_report_only=self._gates_report_only,
                    llm_wired=self._llm is not None,
                )
            else:
                kn = await self._knowledge_for(inp, tenant_slug, conversation_id)
            policy = decide(inp, kn)
            return await self._materialize(
                policy, tenant_slug, history, inp.text, conversation_id, message, context
            )
        except Exception as exc:  # noqa: BLE001 — universal safety net (AGENTS.md principle 3)
            log.warning(
                "inbound.decide_failed", conversation_id=str(conversation_id), error=str(exc)
            )
            return _Decision(reply_body=None, derive=True, reason=f"decide failed: {exc}")

    async def _knowledge_for(
        self,
        inp: TurnInput,
        tenant_slug: str,
        conversation_id,
        *,
        extraction: OrderExtraction | None = None,
        insurer_match: InsurerMatch | None = None,
    ) -> TurnKnowledge:
        """Lookups `decide()` is not allowed to make. Failures degrade to
        empty/unavailable rather than raising — `decide()` fail-closes."""
        tenant = self._tenants_by_slug.get(tenant_slug)
        kn = TurnKnowledge(
            tenant=tenant,
            extraction_wired=self._extraction is not None,
            write_wired=self._write_order is not None,
            gates_report_only=self._gates_report_only,
            llm_wired=self._llm is not None,
            insurer_match=insurer_match,
            extraction=extraction,
        )
        if self._knowledge is not None:
            try:
                kn.coverage_entries = await self._knowledge.list_coverage()
            except Exception as exc:  # noqa: BLE001 — Sheets down is not a lost turn
                log.warning("turn.coverage_unavailable", error=str(exc))
                kn.coverage_unavailable = True
                kn.coverage_entries = None
        else:
            kn.coverage_entries = []

        if kn.extraction is None and conversation_id is not None:
            kn.extraction = await self._latest_extraction(conversation_id)
        if conversation_id is not None:
            kn.order_id = await self._latest_order_id(conversation_id)

        entry = resolved_coverage_entry(inp, kn)
        kn.settled_entry = entry
        if entry is not None and kn.extraction is not None:
            try:
                kn.gates_report = await self._run_gates(tenant_slug, kn.extraction, entry)
            except GatesUnavailable:
                kn.gates_unavailable = True

        pad = load_scratchpad(inp.context)
        dni = extract_dni(inp.text) if inp.text else None
        dni = dni or dni_in_play(inp.context, pad)
        sede_id = inp.context.get("order_sede_id")
        if inp.text and tenant is not None:
            matched = match_sede(inp.text, list(tenant.sedes))
            if matched is not None:
                sede_id = sede_id or matched.id
        remembered = pad.get("sede")
        if sede_id is None and remembered is not None:
            sede_id = remembered.value
        if dni and sede_id:
            kn.patient_status = await self._patient_status(tenant_slug, sede_id, dni)
        kn.preparation = await self._preparation_for(conversation_id)

        if should_classify_deviation(inp, kn):
            kn.deviation = await self._classify_deviation(
                inp.text or "", tenant_slug, conversation_id, inp.state
            )
        return kn

    async def _classify_deviation(
        self, text: str, tenant_slug: str, conversation_id, state: ConversationState
    ) -> DeviationVerdict | None:
        """Mid-step classifier (I/O). `decide()` only reads the verdict."""
        if self._llm is None:
            return None
        tenant_config = self._tenants_by_slug.get(tenant_slug)
        if tenant_config is None:
            return None
        pending = {
            ConversationState.PIDIENDO_DATOS: "¿Me pasás tu DNI?",
            ConversationState.ELIGIENDO_SEDE: "¿En qué sede te atendés?",
            ConversationState.CONFIRMANDO_ALTA: "¿Confirmo el alta?",
            ConversationState.CORRIGIENDO_DATOS: "¿Qué querrías cambiar: la sede o el DNI?",
            ConversationState.VERIFICANDO_COBERTURA: "¿Cuál de estas es tu obra social?",
        }.get(state, "la pregunta pendiente")
        try:
            verdict = await self._llm.classify_deviation(
                build_deviation_prompt(tenant_config, pending),
                text,
                conversation_id=str(conversation_id),
                tenant_id=tenant_slug,
            )
        except Exception as exc:  # noqa: BLE001 — never worse than not asking
            log.warning("deviation.unavailable", error=str(exc))
            return None
        return DeviationVerdict(kind=verdict.kind, reply_text=verdict.reply_text or "")

    async def _materialize(
        self,
        policy,
        tenant_slug: str,
        history: list[dict],
        user_text: str | None,
        conversation_id,
        message: InboundMessage | None,
        context: dict,
    ) -> _Decision:
        tenant = self._tenants_by_slug.get(tenant_slug)
        log.info(
            "turn.decision",
            conversation_id=str(conversation_id) if conversation_id is not None else None,
            acts=[type(act).__name__ for act in policy.acts],
            target=policy.state_target.value if policy.state_target else None,
            derive=policy.derive,
            reason=policy.reason or None,
        )
        reply = await render(
            policy.acts,
            tenant,
            llm=self._llm,
            history=history,
            user_text=user_text,
            conversation_id=str(conversation_id) if conversation_id is not None else None,
        )
        context_updates, outbox, validated = unpack_effects(policy)
        filled: list[tuple[str, dict]] = []
        for outbox_type, payload in outbox:
            body = dict(payload)
            if outbox_type == OUTBOX_TYPE_ORDER_EXTRACT and message is not None:
                body["wa_message_id"] = message.wa_message_id
                body["context"] = context
                body["tenant_slug"] = tenant_slug
                body["conversation_id"] = str(conversation_id)
                if message.media_id:
                    body["media_id"] = message.media_id
            filled.append((outbox_type, body))
        return _Decision(
            reply_body=reply,
            target_state=policy.state_target,
            derive=policy.derive,
            reason=policy.reason,
            context_updates=context_updates,
            outbox_items=filled,
            order_validated_data=validated,
        )

    async def _labwin_outcome_decision(
        self,
        *,
        tenant_slug: str,
        conversation_id,
        context: dict,
        status: str,
        numero: str | None = None,
        reason: str | None = None,
    ) -> _Decision:
        inp = TurnInput(
            kind=TurnKind.LABWIN,
            state=ConversationState.CARGANDO_LABWIN,
            context=context,
            tenant_slug=tenant_slug,
            conversation_id=str(conversation_id),
            labwin_status=status,
            labwin_numero=numero,
            failure_reason=reason,
        )
        kn = TurnKnowledge(
            tenant=self._tenants_by_slug.get(tenant_slug),
            write_wired=self._write_order is not None,
            extraction_wired=self._extraction is not None,
            preparation=context.get("order_preparation"),
        )
        policy = decide(inp, kn)
        return await self._materialize(
            policy, tenant_slug, [], None, conversation_id, None, context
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
            inp = TurnInput(
                kind=TurnKind.EXTRACTION,
                state=ConversationState.EXTRAYENDO,
                context=context,
                tenant_slug=tenant_slug,
                conversation_id=str(conversation_id),
                failure_reason=f"order pipeline failed: {exc}",
            )
            policy = decide(
                inp,
                TurnKnowledge(
                    tenant=self._tenants_by_slug.get(tenant_slug),
                    extraction_wired=self._extraction is not None,
                    write_wired=self._write_order is not None,
                ),
            )
            decision = await self._materialize(
                policy, tenant_slug, [], None, conversation_id, None, context
            )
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
        `labwin_writes`, `orders.labwin_numero` + status, FSM → CONFIRMADA,
        patient-facing reply, and mark the item done.

        Failure semantics follow the roadmap: no blind retry — a retryable
        LabWin error with attempts remaining re-raises so the outbox backs off
        and retries, and the retry goes through verify-then-create (no
        duplicate). Any permanent failure, or the last attempt, derives to a
        human with a fixed message (AGENTS.md principle 3) and the item is finished."""
        tenant_slug = payload["tenant_slug"]
        conversation_id = uuid.UUID(payload["conversation_id"])
        order_id = uuid.UUID(payload["order_id"])
        sede_id = payload["sede_id"]
        logger = log.bind(
            conversation_id=str(conversation_id),
            order_id=str(order_id),
            outbox_id=outbox_item_id,
        )

        async with self._sessionmaker() as session:
            order = await session.get(Order, order_id)
            conversation = await session.get(Conversation, conversation_id)
            sede = await TenantRepository(session).get_sede(tenant_slug, sede_id)
        if order is None or conversation is None or sede is None or not order.extraction:
            # Nothing to write: fail the item and derive — a patient must not
            # be stranded waiting on a write that can never run.
            logger.warning("labwin_create.missing_references")
            context = dict(conversation.context or {}) if conversation is not None else {}
            decision = await self._labwin_outcome_decision(
                tenant_slug=tenant_slug,
                conversation_id=conversation_id,
                context=context,
                status="missing",
                reason="order, conversation or sede not found for write",
            )
            return await self._apply_decision(
                conversation_id, decision, logger, mark_outbox_done=outbox_item_id
            )

        try:
            extraction = OrderExtraction.model_validate(order.extraction)
        except Exception as exc:  # noqa: BLE001 — stored data should validate
            logger.warning("labwin_create.invalid_extraction", error=str(exc))
            decision = await self._labwin_outcome_decision(
                tenant_slug=tenant_slug,
                conversation_id=conversation_id,
                context=dict(conversation.context or {}),
                status="failed",
                reason=f"stored extraction invalid: {exc}",
            )
            return await self._apply_decision(
                conversation_id, decision, logger, mark_outbox_done=outbox_item_id
            )

        context = dict(conversation.context or {})
        payload_body = build_pacientes_payload(
            extraction=extraction,
            validated_data=order.validated_data or {},
            context=context,
            wa_phone=conversation.wa_phone,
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
            decision = await self._labwin_outcome_decision(
                tenant_slug=tenant_slug,
                conversation_id=conversation_id,
                context=context,
                status="dry_run",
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
            decision = await self._labwin_outcome_decision(
                tenant_slug=tenant_slug,
                conversation_id=conversation_id,
                context=context,
                status="failed",
                reason=f"labwin create order failed: {exc}",
            )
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
            decision = await self._labwin_outcome_decision(
                tenant_slug=tenant_slug,
                conversation_id=conversation_id,
                context=context,
                status="failed",
                reason=f"labwin create order failed: {exc}",
            )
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
        decision = await self._labwin_outcome_decision(
            tenant_slug=tenant_slug,
            conversation_id=conversation_id,
            context=context,
            status="success",
            numero=numero,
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
        """First step after a successful extraction: retake, insurer ask or the
        flow chain. Merge (from_order on the scratchpad) then `decide()`.

        A photo is a read when it is a medical order with at least one
        practice. Identity missing or listed in `illegible_fields` is asked
        later by the staged flow, not by a reshoot (ADR 0024).
        """
        written: dict = {}
        if not _extraction_needs_retake(extraction):
            scratchpad = load_scratchpad(context)
            scratchpad.record(
                "dni", extract_dni(extraction.document_number or ""), FactSource.FROM_ORDER
            )
            scratchpad.record(
                "practices",
                [p.name.strip() for p in extraction.practices if p.name and p.name.strip()],
                FactSource.FROM_ORDER,
            )
            scratchpad.record("has_order", True, FactSource.FROM_ORDER)
            written = {SCRATCHPAD_KEY: scratchpad.as_context()}
            context = _merged(context, written)
        inp = TurnInput(
            kind=TurnKind.EXTRACTION,
            state=ConversationState.EXTRAYENDO,
            context=context,
            tenant_slug=tenant_slug,
            conversation_id=str(conversation_id),
        )
        if _extraction_needs_retake(extraction):
            kn = TurnKnowledge(
                tenant=self._tenants_by_slug.get(tenant_slug),
                extraction_wired=self._extraction is not None,
                write_wired=self._write_order is not None,
                extraction=extraction,
            )
        else:
            kn = await self._knowledge_for(
                inp,
                tenant_slug,
                conversation_id,
                extraction=extraction,
                insurer_match=match,
            )
        policy = decide(inp, kn)
        decision = await self._materialize(
            policy, tenant_slug, [], None, conversation_id, None, context
        )
        return replace(decision, context_updates={**written, **decision.context_updates})

    async def _run_gates(
        self, tenant_slug: str, extraction: OrderExtraction, entry: CoverageEntry
    ) -> GatesReport | None:
        """Fetch the gate tables and run the gates. None = gates not wired
        (skipped). Raises GatesUnavailable when the reader is wired but no
        usable tables could be fetched — a write must never skip validation.

        "Usable" excludes a successful read that came back empty: LabWin
        answering 200 with no rows is a failed read in disguise, and validating
        against it would mark everything unknown and blame the patient's order
        for our own connectivity (see GateTables.usable)."""
        if self._gates_reader is None:
            log.warning("gates.disabled", tenant_slug=tenant_slug)
            return None
        try:
            tables = await self._gates_reader(tenant_slug)
        except Exception as exc:  # noqa: BLE001 — any reader failure is an unavailable gate
            log.warning("gates.reader_failed", tenant_slug=tenant_slug, error=str(exc))
            tables = None
        if tables is None:
            raise GatesUnavailable("gate tables unavailable")
        if not tables.usable():
            log.warning(
                "gates.tables_empty",
                tenant_slug=tenant_slug,
                nomen=len(tables.nomen),
                obrasoc=len(tables.obrasoc),
            )
            raise GatesUnavailable("gate tables came back empty")
        return run_gates(
            extraction,
            entry,
            nomen_rows=tables.nomen,
            obrasoc_rows=tables.obrasoc,
            medicos_rows=tables.medicos,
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

    async def _preparation_for(self, conversation_id: uuid.UUID | None) -> str | None:
        """How the patient has to come, for the practices in their order.

        All or nothing: if a single practice does not resolve against the
        studies sheet, this says nothing. A partial answer reads as complete,
        and the study it leaves out may be the one needing the longest fast —
        the whole reason the agent used to deflect this question instead of
        answering it.
        """
        if conversation_id is None or self._knowledge is None:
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
