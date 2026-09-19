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
"""

import asyncio
import re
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
from app.prompts.consulta_general import build_system_prompt
from app.prompts.deviation import build_deviation_prompt
from app.prompts.turn import build_turn_prompt
from app.providers.knowledge import CoverageEntry, normalize
from app.providers.labwin import LabWinError, LabWinProvider
from app.providers.whatsapp import InboundMessage
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import MessageRepository
from app.repositories.orders import OrderRepository
from app.repositories.outbox import (
    OUTBOX_TYPE_LABWIN_CREATE,
    OUTBOX_TYPE_ORDER_EXTRACT,
    OutboxRepository,
)
from app.repositories.tenants import TenantRepository
from app.services.coverage import InsurerMatch, match_candidate, match_insurer
from app.services.gates import GatesReport, GatesUnavailable, run_gates
from app.services.handoff import derive_to_human, enqueue_reply
from app.services.intake import build_pacientes_payload
from app.services.order_intent import detect_order_intent, detect_order_negation
from app.services.preparation import preparation_note
from app.services.reset import ResetCounts, reset_conversation
from app.services.security import SECURITY_REPLY, detect_injection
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


# How many tries a patient gets at each question before the conversation goes
# to a person. One number for all of them used to mean two *total* failures —
# one mistake, one re-ask, out — which was the flow giving up faster than any
# human would (Mariano, 2026-08-22).
#
# Per step rather than one constant so a step can be tuned without touching the
# branches. The photo keeps two: a third unreadable photo rarely reads better,
# and each retry costs a vision call and asks the patient to shoot again.
MAX_ATTEMPTS: dict[str, int] = {
    "foto": 2,
    "obra_social": 3,
    "sede": 3,
    "dni": 3,
    "confirmar": 3,
    "corregir": 3,
}

# How many questions the patient may ask mid-step before the flow stops
# answering them for free. Without a ceiling, text the classifier keeps calling
# a question would loop forever: every turn answers and re-asks, no attempt is
# ever spent, and nothing ends the conversation.
MAX_DEVIATIONS = 3

# Patient-facing copy is rioplatense Spanish, in the sober tone of an
# Argentine laboratory admin — natural and professional, no emojis.
IMAGE_REPLY = (
    "Gracias por la imagen, no la pude procesar en este momento. "
    "Si tenés alguna consulta, escribime por acá."
)
UNSUPPORTED_REPLY = (
    "Por el momento solo puedo leer mensajes de texto. Contame por escrito en qué te puedo ayudar."
)
ORDER_ACK_REPLY = "Recibí la foto, gracias. Estoy revisando la orden y en un momento te confirmo."
ORDER_EXTRACTING_REPLY = "Estoy leyendo la orden. En un momento te confirmo."
ORDER_INVITE_REPLY = (
    "Con gusto. Mandame una foto de la orden y te confirmo la cobertura. "
    "Procurá que se vea completa, con buena luz y sin sombras."
)
# No medical order: never ask for a photo they do not have, and do not write
# LabWin off a chat alone yet. A person picks it up with what the patient
# already said (ADR 0030). The sin-orden path that collects the practices and
# writes LabWin on its own is a later phase of the mostrador plan.
ORDER_SIN_ORDEN_REPLY = (
    "Entendido, sin orden médica también te podemos atender. "
    "Te va a contactar una persona del laboratorio para coordinar cómo seguimos."
)
ORDER_RESEND_REPLY = (
    "No llegué a leer bien la orden. ¿Podés mandarla de nuevo, de frente y con buena luz?"
)
ORDER_UNREADABLE_REPLY = (
    "Sigo sin poder leer la orden. Te derivo con una persona del laboratorio para que "
    "te ayude con el alta."
)
ORDER_PIPELINE_FAILURE_REPLY = (
    "No pude procesar la foto. Te derivo con una persona del laboratorio para que te ayude."
)
ORDER_NO_INSURER_ASK = (
    "En la orden no figura la obra social. ¿Tenés obra social o prepaga? "
    "Si te atendés como particular, también lo gestionamos."
)
ORDER_PARTICULAR_REPLY = (
    "Entendido. Te va a contactar una persona del laboratorio para pasarte los valores "
    "y coordinar el alta."
)
ORDER_ASK_DNI = "¿Me pasás tu DNI para verificar tus datos?"
ORDER_DNI_INVALID = "No me quedó claro el DNI. ¿Podés escribirlo solo en números, de 7 u 8 dígitos?"
ORDER_DNI_GIVE_UP = (
    "Sigo sin poder identificar el DNI. Te derivo con una persona del laboratorio "
    "para que te ayude."
)
ORDER_ASK_SEDE = "¿En qué sede te atendés? {sedes}."
# ADR 0032 — what the patient let slip before we asked. Something they said
# outright is used without a word; something we only *inferred* (they asked
# about a sede, they mentioned an obra social in a question) is put to them as
# a yes/no, because asking about the hours in Wilde is not choosing Wilde.
#
# "que me mencionaste" rather than the plan's "como me preguntaste": the fact
# is inferred whenever it turned up somewhere other than an answer, which is
# usually a question of theirs but not always (a raw-text read when the
# interpreter is down lands here too). Mentioning is true in every case; only
# asking is not.
ORDER_SEDE_CONFIRM = "¿Te anoto en {sede}, que me mencionaste?"
ORDER_SEDE_CHANGED = "Listo, te anoto en {sede}."
ORDER_INSURER_CONFIRM = "¿Te anoto con {insurer}, que me mencionaste?"
ORDER_DNI_CONFIRM = "¿Te anoto con el DNI terminado en {last4}?"
ORDER_SEDE_INVALID = "No me quedó clara la sede. {sedes}."
ORDER_SEDE_GIVE_UP = (
    "Sigo sin poder identificar la sede. Te derivo con una persona del "
    "laboratorio para que te ayude."
)
CANDIDATE_UNRESOLVED_REPLY = (
    "No logro identificar cuál es tu cobertura. Se lo paso a una persona del "
    "laboratorio para que lo confirme y te contacte."
)
ORDER_GATES_FAILED_REPLY = (
    "Revisé la orden y encontré algo que necesita verificación antes del alta. "
    "Se lo paso a una persona del laboratorio para que lo revise y te contacte."
)
ORDER_GATES_UNAVAILABLE_REPLY = (
    "No puedo validar la orden en este momento. Te derivo con una persona "
    "del laboratorio para que te ayude."
)
# F3.3 / ADR 0025 — confirmation before the write. The practice list is
# shown; name, stamp and diagnosis stay off the message. The full text is
# assembled by `_confirmation_copy`.
ORDER_CONFIRM_ASK = "¿Confirmás que registre estos estudios?"
ORDER_CONFIRM_INVALID = "Necesito que me confirmes con un sí o un no."
ORDER_CONFIRM_LIST_INTRO = "Según la orden, estos son los estudios:"
ORDER_CONFIRM_UNREAD_ONE = "Un renglón no se llegó a leer. Eso se confirma en el mostrador."
ORDER_CONFIRM_UNREAD_MANY = "{n} renglones no se llegaron a leer. Eso se confirma en el mostrador."
OUT_OF_SCOPE_REPLY = (
    "Con eso no te puedo ayudar. Sí puedo responderte sobre horarios, sedes, obras "
    "sociales y órdenes de análisis. ¿Te sirve algo de eso?"
)
ORDER_CORRECT_ASK = "Por supuesto. ¿Qué necesitás corregir: la sede o el DNI?"
ORDER_CORRECT_INVALID = "No me quedó claro. ¿Qué necesitás corregir: la sede o el DNI?"
ORDER_CORRECT_GIVE_UP = (
    "No logro identificar qué necesitás corregir. Te derivo con una persona del "
    "laboratorio para que te ayude."
)
ORDER_CONFIRM_DECLINED = (
    "Entendido. Se lo paso a una persona del laboratorio para que te ayude con el alta."
)
ORDER_WRITE_START_REPLY = "Estoy registrando la orden. En un momento te confirmo."
# The order really reached LabWin and came back with a protocol number.
ORDER_REGISTERED_PREFIX = "Tu orden quedó registrada"
# Nothing was written (dry-run, or the F2 read-only closing): say what is true
# — the order is interpreted and the patient can come in — without claiming a
# registration that never happened.
ORDER_PREPARED_PREFIX = "Ya tengo todo listo para tu orden"
ORDER_WRITE_FAILED_REPLY = (
    "No pude registrar la orden en el sistema. Te derivo con una persona del "
    "laboratorio para que te ayude."
)

# Write confirmation (F3.3): normalized (accent-insensitive) yes/no tokens.
_CONFIRM_YES = frozenset(
    {
        "si",
        "sí",
        "dale",
        "dale que si",
        "ok",
        "okey",
        "confirmo",
        "confirmado",
        "de acuerdo",
        "adelante",
        "perfecto",
        "listo",
        "buenisimo",
        "genial",
    }
)
_CONFIRM_NO = frozenset(
    {
        "no",
        "no dale",
        "no, gracias",
        "no gracias",
        "no quiero",
        "parate",
        "no me interesa",
        "dejalo",
        "no, no",
    }
)


def _coverage_dict(entry: CoverageEntry) -> dict:
    """Coverage fields kept in context to build the closing message."""
    return {
        "name": entry.name,
        "conditions_text": entry.conditions_text,
        "requires_authorization": entry.requires_authorization,
        "order_validity_days": entry.order_validity_days,
    }


# One run of digits, tolerating the dots or spaces Argentines write as thousand
# separators *inside* a single number ("30.123.456"). Runs are delimited by any
# other character, which is what keeps a date and a time apart.
_DIGIT_RUN_RE = re.compile(r"\d+(?:[. ]\d{3})+|\d+")


def _extraction_needs_retake(extraction: OrderExtraction) -> bool:
    """Whether a successful vision call still failed the photo-read criterion.

    What matters on the order is the practices (ADR 0024). A usable read is a
    medical order with at least one extracted practice. `is_medical_order=false`
    and an empty practice list share the photo-retake budget (`MAX_ATTEMPTS
    ["foto"]`, then human). Missing or illegible identity is not a retake:
    the staged flow already asks for insurer, sede and DNI when they are
    absent. Pipeline exceptions never reach here — they derive immediately.
    """
    return not extraction.is_medical_order or not extraction.practices


def _extract_dni(text: str) -> str | None:
    """A 6–9 digit document number out of free text (Argentine DNI is 7–8; 6
    covers the oldest patients, 9 is slack).

    The digits must be *contiguous*. The previous version concatenated every
    digit in the message, so "¿puedo ir el 12/03 a las 7:30?" parsed as the DNI
    1203730 — and that number became the patient's HClin, the identity key of
    the LabWin record. A message with two plausible numbers (a document and a
    phone, say) is ambiguous and returns None so the flow asks again rather
    than guessing which one the patient meant.
    """
    candidates = set()
    for run in _DIGIT_RUN_RE.findall(text):
        digits = "".join(c for c in run if c.isdigit())
        if 6 <= len(digits) <= 9:
            candidates.add(digits)
    if len(candidates) == 1:
        return candidates.pop()
    return None


def _is_particular_reply(text: str) -> bool:
    """The patient answered 'no obra social / soy particular'."""
    q = normalize(text)
    if "particular" in q:
        return True
    if q in ("no", "ninguna", "ninguna obra social", "ninguna prepaga", "sin obra social"):
        return True
    return ("no tengo" in q or "no cuento con" in q) and any(
        word in q for word in ("obra", "social", "prepaga", "cobertura")
    )


_STOP_TOKENS = frozenset(
    {
        "sede",
        "de",
        "datos",
        "prueba",
        "la",
        "el",
        "en",
        "me",
        "atendo",
        "atender",
        "voy",
        "a",
        "sucursal",
        "por",
    }
)


def _match_sede(query: str, sedes: list[SedeConfig]) -> SedeConfig | None:
    """Resolve a free-text answer against the tenant's sedes by their
    distinctive name tokens ("la del centro" → Sede Centro). Ambiguous or
    unknown answers return None (the patient is asked again, then handed off)."""
    q = normalize(query)
    hits = []
    for sede in sedes:
        tokens = {
            t
            for t in normalize(sede.name).replace("(", " ").replace(")", " ").split()
            if t not in _STOP_TOKENS
        }
        if any(token in q for token in tokens):
            hits.append(sede)
    return hits[0] if len(hits) == 1 else None


def _match_correction(text: str) -> str | None:
    """Which field the patient named after declining the alta.

    Only sede and dni are on offer, so this stays a keyword match rather than a
    matcher of its own. Naming both, or neither, returns None and the question
    is asked again — guessing here would send them to re-answer something that
    was already right.
    """
    q = normalize(text)
    wants_sede = any(word in q for word in ("sede", "sucursal", "lugar", "direccion"))
    wants_dni = any(word in q for word in ("dni", "documento", "numero de documento"))
    if wants_sede and not wants_dni:
        return "sede"
    if wants_dni and not wants_sede:
        return "dni"
    return None


def _candidate_question(insurer_as_written: str, candidates) -> str:
    lines = [
        f"No me quedó claro cuál es tu obra social en la orden (dice {insurer_as_written!r}). ¿Cuál es?"
    ]
    lines += [f"• {entry.name}" for entry in candidates]
    lines.append("Respondeme con el nombre tal como figura en tu credencial.")
    return "\n".join(lines)


def _confirmation_copy(extraction: OrderExtraction | None, *, unclear: bool = False) -> str:
    """The write-confirmation message: practices the patient is approving.

    Name, stamp and diagnosis stay off the message (ADR 0010 / 0013 still
    hold for those). Unread lines are named as unread, not guessed, and are
    not on the list being confirmed (ADR 0025).
    """
    names = [
        practice.name.strip()
        for practice in (extraction.practices if extraction is not None else [])
        if practice.name and practice.name.strip()
    ]
    unread = 0
    if extraction is not None:
        unread = int(extraction.unread_practice_count or 0)

    blocks: list[str] = []
    if unclear:
        blocks.append(ORDER_CONFIRM_INVALID)
    if names:
        listed = ORDER_CONFIRM_LIST_INTRO + "\n" + "\n".join(f"• {name}" for name in names)
        blocks.append(listed)
    if unread == 1:
        blocks.append(ORDER_CONFIRM_UNREAD_ONE)
    elif unread > 1:
        blocks.append(ORDER_CONFIRM_UNREAD_MANY.format(n=unread))
    blocks.append(ORDER_CONFIRM_ASK)
    return "\n\n".join(blocks)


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


# The yes/no the flow is waiting on for a fact it inferred rather than was
# told: `{"field": "sede" | "dni" | "insurer", "value": ...}` under
# `conversations.context`. It rides in the state that asks that question
# (ELIGIENDO_SEDE, PIDIENDO_DATOS, VERIFICANDO_COBERTURA) rather than in a
# state of its own — the mostrador plan adds no FSM states before phase 5.
PENDING_CONFIRM_KEY = "pending_confirm"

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


def _pending_confirm(context: dict, field: str):
    """The value awaiting a yes/no for `field`, or None."""
    pending = context.get(PENDING_CONFIRM_KEY) or {}
    if not isinstance(pending, dict) or pending.get("field") != field:
        return None
    return pending.get("value")


def _dni_in_play(context: dict, scratchpad: Scratchpad) -> str | None:
    """The document the flow should use.

    What the patient typed beats what the photo said (propuesta §3.5): OCR of
    a handwritten document number is the least reliable reading in the
    pipeline, and the patient is looking at their own DNI while they type it.
    """
    return scratchpad.value_of("dni", FactSource.STATED) or context.get("order_document_number")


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


# States whose text answer goes through `_decide_text` (the Haiku
# conversational turn) rather than a structured-flow step.
_HAIKU_TEXT_STATES = LLM_STATES | {ConversationState.ESPERANDO_ORDEN}


def _interpreter_reads_no_order(proposal: TurnProposal | None) -> bool:
    """Whether the turn interpreter read this message as "I have no order".

    Kept apart from `detect_order_negation` on purpose (ADR 0030): the phrase
    list matches words the patient demonstrably wrote and is trusted to
    derive; this is a model's reading of them and is only ever a hint for the
    Haiku turn. A wrong phrase match is a bug we can see and fix; a wrong
    reading is a bad turn, and a bad turn must not cost a patient a handoff
    they cannot come back from.
    """
    return proposal is not None and proposal.entities.has_order is False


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
    if state in _HAIKU_TEXT_STATES:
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
        """Route by message type and state. Never raises: any failure becomes
        a derivation so the patient always gets an answer.

        `proposal` is this turn's `TurnProposal` (ADR 0030), or None when
        there is none to read. Exactly one branch consults it — the sin-orden
        one — and every branch works with it absent.

        `capture` is what this turn wrote on the scratchpad (ADR 0032). The
        scratchpad itself already reached the branches through `context`; this
        is only for the branches that need to know a fact arrived *now*, which
        today is the confirmation reading "mejor en Quilmes" as a correction.
        """
        if message.type == "image":
            if message.media_id and self._extraction is not None:
                # First beat: ack now, and enqueue the durable extraction
                # pipeline in the same transaction (F3.1). The worker runs it
                # outside any transaction and applies the outcome atomically;
                # the context snapshot travels in the payload so routing sees
                # the state the photo arrived in. Any pending disambiguation
                # is superseded by the new photo.
                return _Decision(
                    reply_body=ORDER_ACK_REPLY,
                    target_state=ConversationState.EXTRAYENDO,
                    context_updates={
                        "pending_insurer_candidates": [],
                        "pending_question": None,
                        PENDING_CONFIRM_KEY: None,
                    },
                    outbox_items=[
                        (
                            OUTBOX_TYPE_ORDER_EXTRACT,
                            {
                                "tenant_slug": tenant_slug,
                                "conversation_id": str(conversation_id),
                                "wa_message_id": message.wa_message_id,
                                "media_id": message.media_id,
                                "context": context,
                            },
                        )
                    ],
                )
            # Media pipeline not configured (e.g. local without a bucket).
            return _Decision(reply_body=IMAGE_REPLY)
        if message.type != "text" or not message.text:
            return _Decision(reply_body=UNSUPPORTED_REPLY)
        injected = detect_injection(message.text)
        if injected:
            # Prompt-injection attempt: answer a fixed refusal without ever
            # calling the LLM, and never escalate (ADR 0008).
            log.warning("security.injection_detected", category=injected)
            return _Decision(reply_body=SECURITY_REPLY)
        if state == ConversationState.VERIFICANDO_COBERTURA:
            return await self._decide_verifying_text(
                message.text, context, tenant_slug, conversation_id
            )
        if state == ConversationState.PIDIENDO_DATOS:
            return await self._decide_datos_text(
                message.text, context, tenant_slug, conversation_id
            )
        if state == ConversationState.ELIGIENDO_SEDE:
            return await self._decide_sede_text(message.text, context, tenant_slug, conversation_id)
        if state == ConversationState.CONFIRMANDO_ALTA:
            return await self._decide_confirmation_text(
                message.text, context, tenant_slug, conversation_id, capture
            )
        if state == ConversationState.CORRIGIENDO_DATOS:
            return await self._decide_correccion_text(
                message.text, context, tenant_slug, conversation_id
            )
        if state == ConversationState.EXTRAYENDO:
            # Vision is in flight (seconds): a patient who writes "gracias" while
            # waiting must not end the automated flow. Acknowledge and stay; the
            # extraction outcome arrives from the worker.
            return _Decision(reply_body=ORDER_EXTRACTING_REPLY)
        if state == ConversationState.CARGANDO_LABWIN:
            # The write is in flight (outbox worker): never strand the patient
            # mid-write — acknowledge and stay; the outcome arrives shortly.
            return _Decision(reply_body=ORDER_WRITE_START_REPLY)
        # The sin-orden branch, in the two halves ADR 0030 keeps apart. The
        # phrase list matches words the patient wrote and is trusted to
        # derive; the interpreter's reading only steers the Haiku turn, so a
        # misread costs one clarifying question instead of a handoff the
        # patient cannot come back from.
        no_order_hint = _interpreter_reads_no_order(proposal)
        if state in (
            ConversationState.INICIO,
            ConversationState.CONSULTA_GENERAL,
            ConversationState.ESPERANDO_ORDEN,
        ) and detect_order_negation(message.text):
            return _Decision(
                reply_body=ORDER_SIN_ORDEN_REPLY,
                derive=True,
                reason="estudio_sin_orden",
            )
        if state == ConversationState.ESPERANDO_ORDEN:
            # Waiting for the order photo but got text: never strand the
            # patient — treat it as a normal turn and return to general chat
            # (a new order announcement will re-invite the photo).
            return await self._decide_text(
                message.text, history, tenant_slug, conversation_id, no_order_hint=no_order_hint
            )
        if state in (ConversationState.INICIO, ConversationState.CONSULTA_GENERAL):
            if detect_order_intent(message.text) and not no_order_hint:
                # The patient announces a medical order: invite the photo and
                # wait for it (deterministic — the LLM never decides
                # transitions). The hint vetoes the invite without deciding
                # anything else: asking for a photo is the one answer that is
                # certainly wrong for a patient who has no order.
                return _Decision(
                    reply_body=ORDER_INVITE_REPLY,
                    target_state=ConversationState.ESPERANDO_ORDEN,
                )
        if state not in LLM_STATES:
            # Only the F4 payment states reach this today (every other state is
            # routed above). Be safe until they are wired: hand off.
            return _Decision(reply_body=None, derive=True, reason=f"unexpected state {state}")
        return await self._decide_text(
            message.text, history, tenant_slug, conversation_id, no_order_hint=no_order_hint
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
            decision = _Decision(
                reply_body=ORDER_PIPELINE_FAILURE_REPLY,
                derive=True,
                reason=f"order pipeline failed: {exc}",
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
            decision = _Decision(
                reply_body=ORDER_WRITE_FAILED_REPLY,
                derive=True,
                reason="order, conversation or sede not found for write",
            )
            return await self._apply_decision(
                conversation_id, decision, logger, mark_outbox_done=outbox_item_id
            )

        try:
            extraction = OrderExtraction.model_validate(order.extraction)
        except Exception as exc:  # noqa: BLE001 — stored data should validate
            logger.warning("labwin_create.invalid_extraction", error=str(exc))
            decision = _Decision(
                reply_body=ORDER_WRITE_FAILED_REPLY,
                derive=True,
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
            decision = _Decision(
                reply_body=_closing_text(context, self._sede(tenant_slug, sede_id)),
                target_state=ConversationState.CONFIRMADA,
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
            decision = _Decision(
                reply_body=ORDER_WRITE_FAILED_REPLY,
                derive=True,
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
            decision = _Decision(
                reply_body=ORDER_WRITE_FAILED_REPLY,
                derive=True,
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
        decision = _Decision(
            reply_body=_closing_text(context, self._sede(tenant_slug, sede_id), numero=numero),
            target_state=ConversationState.CONFIRMADA,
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
        flow chain. Pure routing; identity is never recited here.

        A photo is a read when it is a medical order with at least one
        practice. Identity missing or listed in `illegible_fields` is asked
        later by the staged flow, not by a reshoot (ADR 0024). Practices
        that were read are listed at confirmation (ADR 0025).

        What the order says is written on the scratchpad as `from_order`
        before any of it is routed on (ADR 0032), so the precedence between
        paper and chat is decided in one place instead of at each branch.
        """
        unreadable = _extraction_needs_retake(extraction)
        if unreadable:
            attempts = int(context.get("order_photo_attempts", 0)) + 1
            if attempts < MAX_ATTEMPTS["foto"]:
                return _Decision(
                    reply_body=ORDER_RESEND_REPLY,
                    target_state=ConversationState.CONSULTA_GENERAL,
                    context_updates={"order_photo_attempts": attempts},
                )
            return _Decision(
                reply_body=ORDER_UNREADABLE_REPLY,
                derive=True,
                reason="order photo unreadable after 2 attempts",
                context_updates={"order_photo_attempts": 0},
            )

        scratchpad = load_scratchpad(context)
        scratchpad.record(
            "dni", _extract_dni(extraction.document_number or ""), FactSource.FROM_ORDER
        )
        scratchpad.record(
            "practices",
            [p.name.strip() for p in extraction.practices if p.name and p.name.strip()],
            FactSource.FROM_ORDER,
        )
        scratchpad.record("has_order", True, FactSource.FROM_ORDER)
        written = {SCRATCHPAD_KEY: scratchpad.as_context()}
        decision = await self._route_read_order(
            extraction, match, _merged(context, written), tenant_slug, conversation_id
        )
        return replace(decision, context_updates={**written, **decision.context_updates})

    async def _route_read_order(
        self,
        extraction: OrderExtraction,
        match: InsurerMatch | None,
        context: dict,
        tenant_slug: str,
        conversation_id: uuid.UUID,
    ) -> _Decision:
        """The routing itself, once the order has been read and written down:
        coverage from the order, from the scratchpad, or asked."""
        scratchpad = load_scratchpad(context)
        # Typed beats OCR, and beats it here rather than three branches later:
        # everything downstream reads `order_document_number`.
        dni = _dni_in_play(context, scratchpad)
        insurer = (extraction.insurer_name or "").strip()
        if not insurer:
            settled = await self._coverage_from_scratchpad(
                scratchpad, extraction, context, tenant_slug, conversation_id, dni
            )
            if settled is not None:
                return settled
            return _Decision(
                reply_body=ORDER_NO_INSURER_ASK,
                target_state=ConversationState.VERIFICANDO_COBERTURA,
                context_updates={
                    "pending_question": "obra_social",
                    "order_document_number": dni,
                    "order_photo_attempts": 0,
                },
            )
        if match is not None and match.entry is not None:
            return await self._settle_coverage(
                tenant_slug, conversation_id, context, match.entry, dni, extraction
            )
        if match is not None and match.candidates:
            return _Decision(
                reply_body=_candidate_question(insurer, match.candidates),
                target_state=ConversationState.VERIFICANDO_COBERTURA,
                context_updates={
                    "pending_insurer_candidates": [e.name for e in match.candidates],
                    "order_document_number": dni,
                    "order_photo_attempts": 0,
                    "candidate_attempts": 0,
                },
            )
        return _Decision(
            reply_body=(
                f"La orden menciona {insurer!r}, pero no figura entre las coberturas "
                f"con las que trabajamos. Se lo paso a una persona del laboratorio para "
                f"que lo verifique y te contacte."
            ),
            derive=True,
            reason="insurer not found in coverage sheet",
            context_updates={"order_photo_attempts": 0},
        )

    async def _coverage_from_scratchpad(
        self,
        scratchpad: Scratchpad,
        extraction: OrderExtraction,
        context: dict,
        tenant_slug: str,
        conversation_id: uuid.UUID,
        dni: str | None,
    ) -> _Decision | None:
        """The coverage question, answered off the scratchpad when the patient
        has already answered it in chat. None = still worth asking.

        How they pay is a thing about today, not about the paper, so the chat
        always wins here (propuesta §3.5) — which is why this runs exactly
        where the order named no insurer.
        """
        fact = scratchpad.get("insurer")
        entry = None
        if fact is not None:
            entry = await self._coverage_entry(fact.value)
        if entry is not None and fact.source is not FactSource.INFERRED:
            log.info(
                "scratchpad.coverage_reused",
                conversation_id=str(conversation_id),
                source=fact.source.value,
            )
            return await self._settle_coverage(
                tenant_slug, conversation_id, context, entry, dni, extraction
            )
        if scratchpad.value_of("particular", FactSource.STATED) is True:
            # Same outcome as answering "particular" to the question: a person
            # quotes the price. The difference is that they are not asked to
            # say it twice.
            return _Decision(
                reply_body=ORDER_PARTICULAR_REPLY,
                derive=True,
                reason="patient is particular (stated in chat)",
                context_updates={
                    "pending_question": None,
                    "order_document_number": dni,
                    "order_photo_attempts": 0,
                },
            )
        if entry is not None:
            return _Decision(
                reply_body=ORDER_INSURER_CONFIRM.format(insurer=entry.name),
                target_state=ConversationState.VERIFICANDO_COBERTURA,
                context_updates={
                    "pending_question": "obra_social",
                    "order_document_number": dni,
                    "order_photo_attempts": 0,
                    PENDING_CONFIRM_KEY: {"field": "insurer", "value": entry.name},
                },
            )
        return None

    # -- coverage settlement + gates (F3.2) -----------------------------------

    async def _settle_coverage_with_stored_order(
        self, tenant_slug: str, conversation_id: uuid.UUID, context: dict, entry: CoverageEntry
    ) -> _Decision:
        """Coverage settled from the *text* path (the patient named the insurer
        or picked a candidate): read the order the extraction persisted and
        settle against it."""
        extraction = await self._latest_extraction(conversation_id)
        if extraction is None:
            return _Decision(
                reply_body=None,
                derive=True,
                reason="no stored extraction to run gates",
                context_updates={"pending_question": None, "pending_insurer_candidates": []},
            )
        return await self._settle_coverage(
            tenant_slug,
            conversation_id,
            context,
            entry,
            _dni_in_play(context, load_scratchpad(context)),
            extraction,
        )

    async def _settle_coverage(
        self,
        tenant_slug: str,
        conversation_id: uuid.UUID,
        context: dict,
        entry: CoverageEntry,
        dni: str | None,
        extraction: OrderExtraction,
    ) -> _Decision:
        """Coverage is resolved (an insurer entry matched): run the pre-write
        gates against Nomen/ObraSoc/Medicos, persist the settlement facts, and
        advance the deterministic flow. A critical finding or an unavailable
        gate table derives to a human — unless the gates are report-only, in
        which case the finding is recorded and the flow continues (see
        `_gates_report_only`). The gate outcome travels as
        `order_validated_data` so the order row records it either way."""
        persistence = {
            "order_coverage": _coverage_dict(entry),
            "order_document_number": dni,
            "order_photo_attempts": 0,
            "pending_question": None,
            "pending_insurer_candidates": [],
            PENDING_CONFIRM_KEY: None,
        }
        report: GatesReport | None = None
        try:
            report = await self._run_gates(tenant_slug, extraction, entry)
        except GatesUnavailable:
            if not self._gates_report_only:
                log.warning("gates.unavailable", tenant_slug=tenant_slug)
                return _Decision(
                    reply_body=ORDER_GATES_UNAVAILABLE_REPLY,
                    derive=True,
                    reason="gate tables unavailable",
                    context_updates=persistence,
                )
            log.warning("gates.unavailable_report_only", tenant_slug=tenant_slug)
        if report is not None and report.critical:
            log.warning(
                "gates.critical",
                tenant_slug=tenant_slug,
                findings=report.findings,
                report_only=self._gates_report_only,
            )
            if not self._gates_report_only:
                return _Decision(
                    reply_body=ORDER_GATES_FAILED_REPLY,
                    derive=True,
                    reason=f"critical gate finding: {report.findings}",
                    context_updates=persistence,
                    order_validated_data=report.validated_data,
                )
        merged = _merged(context, persistence)
        decision = await self._advance_flow(
            tenant_slug, merged, conversation_id, extraction=extraction
        )
        combined = dict(persistence)
        combined.update(decision.context_updates)
        return _Decision(
            reply_body=decision.reply_body,
            target_state=decision.target_state,
            derive=decision.derive,
            reason=decision.reason,
            context_updates=combined,
            outbox_items=decision.outbox_items,
            order_validated_data=report.validated_data if report is not None else None,
        )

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

    async def _decide_verifying_text(
        self, text: str, context: dict, tenant_slug: str, conversation_id: uuid.UUID
    ) -> _Decision:
        """Text while the coverage is being settled: the 'do you have an
        insurer?' answer, the candidate pick, or the yes/no on a coverage the
        patient mentioned earlier (ADR 0032)."""
        pending = _pending_confirm(context, "insurer")
        if pending is not None:
            answer = normalize(text)
            if answer in _CONFIRM_YES:
                entry = await self._coverage_entry(str(pending))
                if entry is not None:
                    return await self._settle_coverage_with_stored_order(
                        tenant_slug,
                        conversation_id,
                        _merged(context, {PENDING_CONFIRM_KEY: None}),
                        entry,
                    )
            if answer in _CONFIRM_NO:
                scratchpad = load_scratchpad(context)
                scratchpad.forget("insurer")
                return _Decision(
                    reply_body=ORDER_NO_INSURER_ASK,
                    target_state=ConversationState.VERIFICANDO_COBERTURA,
                    context_updates={
                        "pending_question": "obra_social",
                        PENDING_CONFIRM_KEY: None,
                        SCRATCHPAD_KEY: scratchpad.as_context(),
                    },
                )

        candidates = context.get("pending_insurer_candidates") or []
        if candidates:
            try:
                entries = await self._knowledge.list_coverage() if self._knowledge else []
            except Exception as exc:  # noqa: BLE001 — Sheets down with expired cache
                return _Decision(
                    reply_body=None,
                    derive=True,
                    reason=f"coverage unavailable during disambiguation: {exc}",
                )
            # Keep the order we showed them: "la primera" only means anything
            # against the list as it was printed.
            by_name = {e.name: e for e in entries}
            candidate_entries = [by_name[name] for name in candidates if name in by_name]
            entry = match_candidate(candidate_entries, text)
            if entry is not None:
                return await self._settle_coverage_with_stored_order(
                    tenant_slug, conversation_id, context, entry
                )
            asked = await self._answer_deviation(
                text,
                context,
                tenant_slug,
                conversation_id,
                pending="¿Cuál de estas es tu obra social?",
                reask=_candidate_question(text, candidate_entries),
                target_state=ConversationState.VERIFICANDO_COBERTURA,
            )
            if asked is not None:
                return asked
            attempts = int(context.get("candidate_attempts", 0)) + 1
            if attempts < MAX_ATTEMPTS["obra_social"]:
                # Until 2026-08-22 this branch derived on the first miss — the
                # only step in the flow with no second chance, and the one where
                # the patient is picking from a list we wrote.
                return _Decision(
                    reply_body=_candidate_question(text, candidate_entries),
                    target_state=ConversationState.VERIFICANDO_COBERTURA,
                    context_updates={"candidate_attempts": attempts},
                )
            return _Decision(
                reply_body=CANDIDATE_UNRESOLVED_REPLY,
                derive=True,
                reason="candidate not resolved after 3 attempts",
                context_updates={
                    "pending_insurer_candidates": [],
                    "pending_question": None,
                    "candidate_attempts": 0,
                },
            )

        if _is_particular_reply(text):
            return _Decision(
                reply_body=ORDER_PARTICULAR_REPLY,
                derive=True,
                reason="patient is particular",
                context_updates={"pending_question": None},
            )
        try:
            entries = await self._knowledge.list_coverage() if self._knowledge else []
        except Exception as exc:  # noqa: BLE001 — Sheets down with expired cache
            return _Decision(reply_body=None, derive=True, reason=f"coverage unavailable: {exc}")
        match = match_insurer(entries, text)
        if match is not None and match.entry is not None:
            return await self._settle_coverage_with_stored_order(
                tenant_slug, conversation_id, context, match.entry
            )
        if match is not None and match.candidates:
            return _Decision(
                reply_body=_candidate_question(text, match.candidates),
                target_state=ConversationState.VERIFICANDO_COBERTURA,
                context_updates={
                    "pending_insurer_candidates": [e.name for e in match.candidates],
                    "candidate_attempts": 0,
                },
            )
        return _Decision(
            reply_body=(
                f"{text!r} no figura entre las coberturas con las que trabajamos. "
                f"Se lo paso a una persona del laboratorio para que lo verifique y "
                f"te contacte."
            ),
            derive=True,
            reason="insurer not found in coverage sheet",
            context_updates={"pending_question": None},
        )

    async def _decide_datos_text(
        self, text: str, context: dict, tenant_slug: str, conversation_id: uuid.UUID
    ) -> _Decision:
        """Text while PIDIENDO_DATOS: the patient's DNI.

        The question may be a yes/no on a document we only inferred (ADR 0032),
        shown by its last four digits — enough for the patient to recognise
        their own, not enough for the number to travel in a message they did
        not write. A `no`, or another number, replaces it.
        """
        sede_id = context.get("order_sede_id")
        pending = _pending_confirm(context, "dni")
        if pending is not None:
            answer = normalize(text)
            if answer in _CONFIRM_YES:
                return await self._accept_dni(
                    tenant_slug, context, conversation_id, sede_id, str(pending)
                )
            if answer in _CONFIRM_NO:
                scratchpad = load_scratchpad(context)
                scratchpad.forget("dni")
                return _Decision(
                    reply_body=ORDER_ASK_DNI,
                    target_state=ConversationState.PIDIENDO_DATOS,
                    context_updates={
                        "pending_question": "dni",
                        PENDING_CONFIRM_KEY: None,
                        SCRATCHPAD_KEY: scratchpad.as_context(),
                    },
                )

        dni = _extract_dni(text)
        if dni is None:
            asked = await self._answer_deviation(
                text,
                context,
                tenant_slug,
                conversation_id,
                pending="¿Me pasás tu DNI?",
                reask=ORDER_ASK_DNI,
                target_state=ConversationState.PIDIENDO_DATOS,
            )
            if asked is not None:
                return asked
            attempts = int(context.get("dni_attempts", 0)) + 1
            if attempts < MAX_ATTEMPTS["dni"]:
                return _Decision(
                    reply_body=ORDER_DNI_INVALID,
                    target_state=ConversationState.PIDIENDO_DATOS,
                    context_updates={"dni_attempts": attempts},
                )
            return _Decision(
                reply_body=ORDER_DNI_GIVE_UP,
                derive=True,
                reason="dni not resolved after 2 attempts",
                context_updates={"dni_attempts": 0, "pending_question": None},
            )
        return await self._accept_dni(tenant_slug, context, conversation_id, sede_id, dni)

    async def _accept_dni(
        self,
        tenant_slug: str,
        context: dict,
        conversation_id: uuid.UUID,
        sede_id,
        dni: str,
    ) -> _Decision:
        """The document the patient typed: on the paper as `stated`, which is
        what makes it outrank the photo from here on, and in the context, which
        is what makes it survive the turn."""
        scratchpad = load_scratchpad(context)
        scratchpad.record("dni", dni, FactSource.STATED, correction=True)
        given = {
            "order_document_number": dni,
            "dni_attempts": 0,
            PENDING_CONFIRM_KEY: None,
            SCRATCHPAD_KEY: scratchpad.as_context(),
        }
        decision = await self._after_dni(
            tenant_slug, _merged(context, given), sede_id, dni, conversation_id
        )
        return replace(decision, context_updates={**given, **decision.context_updates})

    async def _decide_sede_text(
        self, text: str, context: dict, tenant_slug: str, conversation_id: uuid.UUID
    ) -> _Decision:
        """Text while ELIGIENDO_SEDE: which branch the patient attends.

        Until the split this shared a state with the write confirmation and the
        two were told apart by `pending_question`; the state says it now.

        Since ADR 0032 the question may be a yes/no ("¿Te anoto en Wilde, que
        me mencionaste?") rather than the open one. A `sí` takes the inferred
        sede, a `no` drops it and asks openly, and naming another sede replaces
        it through the ordinary matching below — which is the same three
        answers the open question accepts, in the same state.
        """
        pending = _pending_confirm(context, "sede")
        if pending is not None:
            answer = normalize(text)
            confirmed = self._sede(tenant_slug, pending)
            if answer in _CONFIRM_YES and confirmed is not None:
                return await self._accept_sede(tenant_slug, context, conversation_id, confirmed)
            if answer in _CONFIRM_NO:
                scratchpad = load_scratchpad(context)
                scratchpad.forget("sede")
                return _Decision(
                    reply_body=ORDER_ASK_SEDE.format(sedes=self._sedes_names(tenant_slug)),
                    target_state=ConversationState.ELIGIENDO_SEDE,
                    context_updates={
                        "pending_question": "sede",
                        PENDING_CONFIRM_KEY: None,
                        SCRATCHPAD_KEY: scratchpad.as_context(),
                    },
                )

        sede = _match_sede(text, self._tenant_sedes(tenant_slug))
        if sede is None:
            sedes = self._sedes_names(tenant_slug)
            asked = await self._answer_deviation(
                text,
                context,
                tenant_slug,
                conversation_id,
                pending="¿En qué sede te atendés?",
                reask=ORDER_ASK_SEDE.format(sedes=sedes),
                target_state=ConversationState.ELIGIENDO_SEDE,
            )
            if asked is not None:
                return asked
            attempts = int(context.get("sede_attempts", 0)) + 1
            if attempts < MAX_ATTEMPTS["sede"]:
                return _Decision(
                    reply_body=ORDER_SEDE_INVALID.format(sedes=self._sedes_names(tenant_slug)),
                    target_state=ConversationState.ELIGIENDO_SEDE,
                    context_updates={"sede_attempts": attempts},
                )
            return _Decision(
                reply_body=ORDER_SEDE_GIVE_UP,
                derive=True,
                reason="sede not resolved after 2 attempts",
                context_updates={"sede_attempts": 0, "pending_question": None},
            )
        return await self._accept_sede(tenant_slug, context, conversation_id, sede)

    async def _accept_sede(
        self,
        tenant_slug: str,
        context: dict,
        conversation_id: uuid.UUID,
        sede: SedeConfig,
    ) -> _Decision:
        """The patient chose (or confirmed) a sede: record it as theirs and
        carry on with the chain. Written to the scratchpad as `stated` so no
        later step — a correction, a second order — treats it as a guess
        again."""
        scratchpad = load_scratchpad(context)
        scratchpad.record("sede", sede.id, FactSource.STATED, correction=True)
        chosen = {
            "order_sede_id": sede.id,
            "sede_attempts": 0,
            PENDING_CONFIRM_KEY: None,
            SCRATCHPAD_KEY: scratchpad.as_context(),
        }
        decision = await self._advance_flow(tenant_slug, _merged(context, chosen), conversation_id)
        return replace(decision, context_updates={**chosen, **decision.context_updates})

    async def _decide_confirmation_text(
        self,
        text: str,
        context: dict,
        tenant_slug: str,
        conversation_id: uuid.UUID,
        capture: "_TurnCapture | None" = None,
    ) -> _Decision:
        """The F3.3 write confirmation. Yes enqueues the durable
        `labwin_create_order` write. The message lists the extracted
        practices; identity and diagnosis stay off it (ADR 0025).

        'No' used to derive. It no longer does: a patient who declines the
        confirmation is almost always trying to fix something, and sending them
        to the queue answered a question they had not asked. They are offered
        the two fields they gave us instead (Mariano, 2026-08-22).
        """
        extraction = await self._latest_extraction(conversation_id)
        q = normalize(text)
        if q in _CONFIRM_YES:
            order_id = await self._latest_order_id(conversation_id)
            sede_id = context.get("order_sede_id")
            if order_id is None or sede_id is None:
                return _Decision(
                    reply_body=None,
                    derive=True,
                    reason="no stored order to write",
                    context_updates={"pending_question": None},
                )
            return _Decision(
                reply_body=ORDER_WRITE_START_REPLY,
                target_state=ConversationState.CARGANDO_LABWIN,
                context_updates={"pending_question": None},
                outbox_items=[
                    (
                        OUTBOX_TYPE_LABWIN_CREATE,
                        {
                            "tenant_slug": tenant_slug,
                            "conversation_id": str(conversation_id),
                            "order_id": str(order_id),
                            "sede_id": sede_id,
                        },
                    )
                ],
            )
        if q in _CONFIRM_NO:
            return _Decision(
                reply_body=ORDER_CORRECT_ASK,
                target_state=ConversationState.CORRIGIENDO_DATOS,
                context_updates={"confirm_attempts": 0, "correct_attempts": 0},
            )
        # "Mejor en Quilmes" is neither a yes nor a no: it is the correction
        # the yes/no menu exists to reach, said directly (ADR 0032). Only the
        # sede moves — the document and the practices are not what they
        # corrected — and the confirmation is shown again with the new branch.
        moved = capture.stated_now("sede") if capture is not None else None
        if moved is not None and moved != context.get("order_sede_id"):
            sede = self._sede(tenant_slug, moved)
            if sede is not None:
                return _Decision(
                    reply_body=(
                        f"{ORDER_SEDE_CHANGED.format(sede=sede.name)}\n\n"
                        f"{_confirmation_copy(extraction)}"
                    ),
                    target_state=ConversationState.CONFIRMANDO_ALTA,
                    context_updates={
                        "order_sede_id": sede.id,
                        "confirm_attempts": 0,
                        PENDING_CONFIRM_KEY: None,
                    },
                )
        asked = await self._answer_deviation(
            text,
            context,
            tenant_slug,
            conversation_id,
            pending="¿Confirmo el alta?",
            reask=_confirmation_copy(extraction),
            target_state=ConversationState.CONFIRMANDO_ALTA,
        )
        if asked is not None:
            return asked
        # Unclear answer: ask again, then give up and derive.
        attempts = int(context.get("confirm_attempts", 0)) + 1
        if attempts < MAX_ATTEMPTS["confirmar"]:
            return _Decision(
                reply_body=_confirmation_copy(extraction, unclear=True),
                target_state=ConversationState.CONFIRMANDO_ALTA,
                context_updates={"confirm_attempts": attempts},
            )
        return _Decision(
            reply_body=ORDER_CONFIRM_DECLINED,
            derive=True,
            reason="write confirmation unclear after 3 attempts",
            context_updates={"pending_question": None, "confirm_attempts": 0},
        )

    async def _answer_deviation(
        self,
        text: str,
        context: dict,
        tenant_slug: str,
        conversation_id: uuid.UUID,
        *,
        pending: str,
        reask: str,
        target_state: ConversationState,
    ) -> _Decision | None:
        """The patient said something other than the answer. If it was a
        question — one this laboratory can answer, or one it cannot — reply and
        re-ask without spending an attempt. None means it was a failed attempt
        at the answer, and the caller counts it exactly as it did before.

        Off topic costs no attempt either, which mirrors what the general chat
        does with the same message: "¿cuántos grados hace?" is not the patient
        failing to give us their DNI, it is the patient asking about the
        weather. Both kinds draw from the same ceiling, so neither can loop.

        Every failure path returns None on purpose. This branch can only add
        answers: if the classifier is missing, unavailable, unparsable or over
        its ceiling, the flow behaves exactly as it did before it existed.
        Deriving from here would make asking a question *worse* than it was.
        """
        if self._llm is None:
            return None
        tenant_config = self._tenants_by_slug.get(tenant_slug)
        if tenant_config is None:
            return None
        asked = int(context.get("deviation_count", 0))
        if asked >= MAX_DEVIATIONS:
            return None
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
        if verdict.kind not in ("pregunta", "fuera_de_alcance"):
            return None
        if not verdict.reply_text.strip():
            return None
        log.info("deviation.answered", pending=pending, kind=verdict.kind, asked=asked + 1)
        # The answer is the model's; the pending question is ours, verbatim.
        return _Decision(
            reply_body=f"{verdict.reply_text.strip()}\n\n{reask}",
            target_state=target_state,
            context_updates={"deviation_count": asked + 1},
        )

    async def _decide_correccion_text(
        self, text: str, context: dict, tenant_slug: str, conversation_id: uuid.UUID
    ) -> _Decision:
        """Which field the patient wants to fix, after declining the alta.

        Only the two they gave us are on offer. Changing the obra social would
        re-run the coverage match and the gates, so the order could still end up
        derived after we made them choose — out of scope on purpose
        (Mariano, 2026-08-22); naming it here derives, as before.

        The field is cleared and `_advance_flow` is left to notice it is missing.
        That way the correction re-enters the same chain everyone else walks,
        and it climbs back to the confirmation on its own.

        Clearing it means clearing it off the scratchpad too (ADR 0032). The
        first cut of phase 2 only cleared the context key, so the chain read
        the sede straight back off the paper, skipped the question the patient
        had just asked for, and drove into a transition the FSM does not
        declare — the patient asked to fix their sede and got a handoff. The
        replay caught it (fixture 3, turn "La sede"). A field named here is
        the patient telling us that what we hold is wrong, which is exactly
        when a remembered fact must be forgotten.
        """
        field = _match_correction(text)
        if field is None:
            asked = await self._answer_deviation(
                text,
                context,
                tenant_slug,
                conversation_id,
                pending="¿Qué querrías cambiar: la sede o el DNI?",
                reask=ORDER_CORRECT_ASK,
                target_state=ConversationState.CORRIGIENDO_DATOS,
            )
            if asked is not None:
                return asked
            attempts = int(context.get("correct_attempts", 0)) + 1
            if attempts < MAX_ATTEMPTS["corregir"]:
                return _Decision(
                    reply_body=ORDER_CORRECT_INVALID,
                    target_state=ConversationState.CORRIGIENDO_DATOS,
                    context_updates={"correct_attempts": attempts},
                )
            return _Decision(
                reply_body=ORDER_CORRECT_GIVE_UP,
                derive=True,
                reason="correction field not resolved after 3 attempts",
                context_updates={"correct_attempts": 0, "pending_question": None},
            )

        cleared = {"sede": "order_sede_id", "dni": "order_document_number"}[field]
        scratchpad = load_scratchpad(context)
        scratchpad.forget(field)
        dropped = {
            cleared: None,
            "correct_attempts": 0,
            PENDING_CONFIRM_KEY: None,
            SCRATCHPAD_KEY: scratchpad.as_context(),
        }
        decision = await self._advance_flow(tenant_slug, _merged(context, dropped), conversation_id)
        # `_advance_flow` reads the dict it is handed but only persists what it
        # puts in context_updates, so the cleared field has to be carried out
        # explicitly — otherwise the old value survives in the stored context
        # and the next pass through the chain skips the question we just asked.
        return replace(decision, context_updates={**dropped, **decision.context_updates})

    async def _latest_order_id(self, conversation_id: uuid.UUID) -> uuid.UUID | None:
        """The id of the most recent order of a conversation, or None."""
        async with self._sessionmaker() as session:
            order = await OrderRepository(session).latest_for_conversation(conversation_id)
        return order.id if order is not None else None

    async def _advance_flow(
        self,
        tenant_slug: str,
        context: dict,
        conversation_id: uuid.UUID | None = None,
        extraction: OrderExtraction | None = None,
    ) -> _Decision:
        """Next patient-facing step once the coverage is settled:
        ask sede → ask dni → confirmation (F3.3) or closing. Deterministic;
        one step per message.

        `extraction` is the order this chain is about, when the caller already
        holds it. It matters only for the confirmation copy, and only on the
        path that reaches it in the same turn the photo was read: the order row
        is written by `_apply_decision`, *after* this runs, so reading it back
        here would find the previous order or none at all. Every other caller
        arrives a turn or more later and leaves it None.

        Since ADR 0032 each of those questions is asked only if the scratchpad
        cannot answer it. A `stated` fact fills the slot and the question is
        skipped outright; an `inferred` one fills it and is put to the patient
        as a yes/no in the same state that would have asked openly.
        """
        scratchpad = load_scratchpad(context)
        filled: dict = {}

        sede_id = context.get("order_sede_id")
        if sede_id is None:
            remembered = self._remembered_sede(tenant_slug, scratchpad)
            if remembered is not None:
                sede, source = remembered
                if source is FactSource.INFERRED:
                    return _Decision(
                        reply_body=ORDER_SEDE_CONFIRM.format(sede=sede.name),
                        target_state=ConversationState.ELIGIENDO_SEDE,
                        context_updates={
                            "pending_question": "sede",
                            "deviation_count": 0,
                            PENDING_CONFIRM_KEY: {"field": "sede", "value": sede.id},
                        },
                    )
                sede_id = sede.id
                filled["order_sede_id"] = sede.id
        if sede_id is None:
            return _Decision(
                reply_body=ORDER_ASK_SEDE.format(sedes=self._sedes_names(tenant_slug)),
                target_state=ConversationState.ELIGIENDO_SEDE,
                context_updates={
                    "pending_question": "sede",
                    "deviation_count": 0,
                    PENDING_CONFIRM_KEY: None,
                },
            )

        dni = _dni_in_play(context, scratchpad)
        if dni is None:
            inferred = scratchpad.value_of("dni", FactSource.INFERRED)
            if inferred:
                return _Decision(
                    reply_body=ORDER_DNI_CONFIRM.format(last4=str(inferred)[-4:]),
                    target_state=ConversationState.PIDIENDO_DATOS,
                    context_updates={
                        "pending_question": "dni",
                        "order_sede_id": sede_id,
                        "deviation_count": 0,
                        PENDING_CONFIRM_KEY: {"field": "dni", "value": inferred},
                        **filled,
                    },
                )
            return _Decision(
                reply_body=ORDER_ASK_DNI,
                target_state=ConversationState.PIDIENDO_DATOS,
                context_updates={
                    "pending_question": "dni",
                    "order_sede_id": sede_id,
                    "deviation_count": 0,
                    PENDING_CONFIRM_KEY: None,
                    **filled,
                },
            )
        decision = await self._after_dni(
            tenant_slug, context, sede_id, dni, conversation_id, extraction=extraction
        )
        return replace(decision, context_updates={**filled, **decision.context_updates})

    def _remembered_sede(
        self, tenant_slug: str, scratchpad: Scratchpad
    ) -> tuple[SedeConfig, FactSource] | None:
        """The sede on the scratchpad, if it is still one of this tenant's."""
        fact = scratchpad.get("sede")
        if fact is None:
            return None
        sede = self._sede(tenant_slug, fact.value)
        return (sede, fact.source) if sede is not None else None

    async def _after_dni(
        self,
        tenant_slug: str,
        context: dict,
        sede_id,
        dni: str,
        conversation_id: uuid.UUID | None = None,
        extraction: OrderExtraction | None = None,
    ) -> _Decision:
        """Once the patient's document is known: validate against LabWin
        (best-effort) and, when the write path is wired (F3.3), ask the write
        confirmation; otherwise close with the read-only 'acercate' message.

        `order_document_number` is persisted here, which it was not until
        ADR 0032: a DNI the patient *typed* reached this method and was used
        for the LabWin lookup, but never made it into the context, so the
        write fell back to whatever the photo said and a sede-only correction
        re-asked a document already given. Found by the phase 3 replay.
        """
        status = await self._patient_status(tenant_slug, sede_id, dni)
        sede = self._sede(tenant_slug, sede_id)
        preparation = await self._preparation_for(conversation_id)
        context_updates = {
            "order_preparation": preparation,
            "order_patient_status": status,
            "order_sede_id": sede_id,
            "order_document_number": dni,
            "pending_question": None,
            "pending_insurer_candidates": [],
            PENDING_CONFIRM_KEY: None,
            "order_photo_attempts": 0,
            "dni_attempts": 0,
            "sede_attempts": 0,
            "candidate_attempts": 0,
            "deviation_count": 0,
        }
        if self._write_order is not None:
            # F3.3: everything gathered — show the practices and confirm the write.
            if extraction is None and conversation_id is not None:
                extraction = await self._latest_extraction(conversation_id)
            return _Decision(
                reply_body=_confirmation_copy(extraction),
                target_state=ConversationState.CONFIRMANDO_ALTA,
                context_updates={**context_updates, "pending_question": "confirmar"},
            )
        return _Decision(
            reply_body=_closing_text(context, sede),
            target_state=ConversationState.CONSULTA_GENERAL,
            context_updates=context_updates,
        )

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

    def _sedes_names(self, tenant_slug: str) -> str:
        """Comma-separated sede names for a question prompt."""
        return ", ".join(s.name for s in self._tenant_sedes(tenant_slug))

    # -- general chat ---------------------------------------------------------

    async def _decide_text(
        self,
        text: str,
        history: list[dict],
        tenant_slug: str,
        conversation_id: uuid.UUID,
        no_order_hint: bool = False,
    ) -> _Decision:
        """The Haiku conversational turn.

        `no_order_hint` says the interpreter read this message as "I have no
        medical order" without the phrase list agreeing (ADR 0030). It reaches
        the model as a reading, not a fact, and its only hard effect is that
        this turn does not ask for the photo of an order the patient may not
        have. Whether to ask or to derive stays with the prompt, which already
        has a rule for each.
        """
        try:
            tenant_config = self._tenants_by_slug.get(tenant_slug)
            if self._llm is None or tenant_config is None:
                return _Decision(
                    reply_body=None,
                    derive=True,
                    reason="llm or tenant config not available",
                )

            insurer_names = None
            if self._knowledge is not None:
                # KnowledgeUnavailable propagates to the except: never invent.
                insurer_names = await self._knowledge.list_insurers()

            system = build_system_prompt(tenant_config, insurer_names, no_order_hint=no_order_hint)
            proposal = await self._llm.converse(
                system,
                history,
                text,
                conversation_id=str(conversation_id),
                tenant_id=tenant_config.id,
            )

            # The LLM proposes; from here on deterministic code disposes.
            if proposal.intent == "pedir_humano":
                return _Decision(reply_body=None, derive=True, reason="llm intent pedir_humano")
            if proposal.intent == "fuera_de_alcance":
                # Off topic is not a reason to fetch a person. Until 2026-08-22
                # both collapsed into pedir_humano, so "¿cuántos grados hace?"
                # sent the conversation to DERIVADO_HUMANO — and from there the
                # patient's next, perfectly valid question was met with silence.
                # Decline, stay put, keep waiting.
                log.info("inbound.out_of_scope", conversation_id=str(conversation_id))
                return _Decision(
                    reply_body=proposal.reply_text or OUT_OF_SCOPE_REPLY,
                    target_state=ConversationState.CONSULTA_GENERAL,
                )

            body = proposal.reply_text
            if proposal.insurer_mention and self._knowledge is not None:
                entry = await self._knowledge.get_coverage(proposal.insurer_mention)
                if entry is not None and entry.conditions_text:
                    # Curated content, quoted verbatim — appended by code.
                    body = f"{proposal.reply_text}\n\n{entry.conditions_text}"
            return _Decision(reply_body=body, target_state=ConversationState.CONSULTA_GENERAL)
        except Exception as exc:  # noqa: BLE001 — universal safety net (AGENTS.md principle 3):
            # any unexpected failure must end in a human handoff, never a crash.
            log.warning(
                "inbound.decide_failed", conversation_id=str(conversation_id), error=str(exc)
            )
            return _Decision(reply_body=None, derive=True, reason=f"decide failed: {exc}")


def _closing_text(context: dict, sede: SedeConfig | None, numero: str | None = None) -> str:
    """The final message: no patient data recited back, just what the patient
    needs — sede, coverage conditions verbatim, and how to proceed.

    `numero` is the LabWin protocol number, present only when the order was
    really created. Without it nothing was written (dry-run, or the F2
    read-only closing), and the copy must not claim a registration the
    laboratory's system never received.

    Emphasis is WhatsApp's `*bold*`, not Markdown's `**bold**` — the curated
    coverage text in the sheet is already written that way, and the asterisks
    of the other syntax reach the patient as literal characters.
    """
    coverage = context.get("order_coverage") or {}
    sede_name = sede.name if sede else "(sede pendiente)"
    if numero:
        lines = [f"{ORDER_REGISTERED_PREFIX} en *{sede_name}* con el número *{numero}*."]
    else:
        lines = [f"{ORDER_PREPARED_PREFIX} en *{sede_name}*."]
    if coverage.get("name"):
        lines.append(f"Te confirmo la cobertura: *{coverage['name']}*.")
    body = "\n".join(lines)
    if coverage.get("conditions_text"):
        body += f"\n\n{coverage['conditions_text']}"
    extras = []
    if coverage.get("requires_authorization"):
        extras.append("Requiere autorización previa.")
    if coverage.get("order_validity_days"):
        extras.append(f"Vigencia de la orden: {coverage['order_validity_days']} días.")
    if extras:
        body += "\n\n" + "\n".join(extras)
    preparation = context.get("order_preparation")
    if preparation:
        # Verbatim from the studies sheet, assembled by code — the model never
        # writes preparation instructions (AGENTS.md principle 4).
        body += f"\n\n{preparation}"
    if sede and sede.opening_hours:
        body += (
            f"\n\nTe esperamos en el horario de {sede.opening_hours}. "
            "Podés acercarte cuando te resulte cómodo para hacerte los estudios."
        )
    else:
        body += "\n\nPodés acercarte cuando te resulte cómodo para hacerte los estudios."
    return body
