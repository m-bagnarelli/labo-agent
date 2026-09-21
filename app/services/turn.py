"""The turn policy: proposal + paper → acts. No I/O, no model.

Phase 5 of the mostrador redesign. `decide()` is the only place that chooses
what happens this turn. The durable paper is the request form (ADR 0034);
wizard conversation states are gone. Knowledge (coverage rows, gate tables,
tenant sedes) is passed in already fetched; this module never talks to
Sheets, LabWin, or Anthropic. The model may have *read* the turn
(`TurnProposal`); it does not pick the act. Compose (ADR 0043) writes the
WhatsApp line from the `ReplyBrief` this module emits.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from app.domain.acts import (
    AckPhoto,
    AnswerFaq,
    AskSlot,
    Closing,
    ConfirmList,
    DialogueAct,
    Handoff,
    InvitePhoto,
    Refuse,
    Waiting,
)
from app.domain.conversation import ConversationState
from app.domain.order import ExtractedPractice, OrderExtraction
from app.domain.reply import ReplyBrief
from app.domain.request import (
    ConfirmStatus,
    RequestForm,
    RequestKind,
    RequestStatus,
    request_from_scratchpad,
)
from app.domain.scratchpad import (
    SCRATCHPAD_KEY,
    FactSource,
    Scratchpad,
    load_scratchpad,
)
from app.domain.tenant import Sede as SedeConfig
from app.domain.tenant import Tenant as TenantConfig
from app.domain.turn import TurnIntent, TurnProposal
from app.providers.knowledge import CoverageEntry, normalize
from app.services.brief import build_reply_brief
from app.services.coverage import InsurerMatch, match_candidate, match_insurer
from app.services.coverage_practice import PracticeCoverageVerdict, evaluate_practice_coverage
from app.services.gates import GatesReport, GateTables, run_gates
from app.services.opening_hours import hours_clause_for_day, hours_span, named_weekday
from app.services.order_intent import detect_order_negation
from app.services.security import detect_injection
from app.services.validators import claimed_practice_names, match_practices, resolve_insurer

# How many tries a patient gets at each question before the conversation goes
# to a person. Per step rather than one constant (ADR 0020).
MAX_ATTEMPTS: dict[str, int] = {
    "foto": 2,
    "obra_social": 3,
    "sede": 3,
    "dni": 3,
    "confirmar": 3,
    "corregir": 3,
}

# Mid-step FAQs that are answered for free, without spending an attempt.
MAX_DEVIATIONS = 3

PENDING_CONFIRM_KEY = "pending_confirm"

_FAQ_INTENTS = frozenset({TurnIntent.FAQ_HOURS, TurnIntent.FAQ_COVERAGE, TurnIntent.FAQ_PREP})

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

_DIGIT_RUN_RE = re.compile(r"\d+(?:[. ]\d{3})+|\d+")

LLM_STATES = frozenset({ConversationState.INICIO, ConversationState.DONE})


@dataclass(frozen=True)
class TurnForm:
    """What the desk knows this turn. `request` is the durable paper (ADR
    0034); `facts` is the scratchpad of anything said before a request
    existed, still merged in on open. `message_type` is WhatsApp's, plus two
    synthetic values the outbox handlers use: `extraction_outcome`,
    `write_outcome`."""

    state: ConversationState
    context: dict
    message_type: str
    text: str | None = None
    media_id: str | None = None
    tenant_slug: str = ""
    conversation_id: str = ""
    proposal: TurnProposal | None = None
    facts: Scratchpad = field(default_factory=Scratchpad)
    facts_changed: frozenset[str] = field(default_factory=frozenset)
    request: RequestForm = field(default_factory=RequestForm)
    extraction: OrderExtraction | None = None
    insurer_match: InsurerMatch | None = None
    order_id: str | None = None
    write_ok: bool | None = None
    protocol_number: str | None = None
    first_touch: bool = False

    def stated_now(self, field: str):
        if field not in self.facts_changed:
            return None
        fact = self.facts.get(field)
        return fact.value if fact is not None and fact.source is FactSource.STATED else None


@dataclass(frozen=True)
class Knowledge:
    """Lookups already performed by the caller. None of these is fetched here."""

    tenant: TenantConfig | None
    coverage: tuple[CoverageEntry, ...] = ()
    coverage_unavailable: bool = False
    write_path_wired: bool = False
    extraction_wired: bool = False
    preparation: str | None = None


@dataclass(frozen=True)
class Gates:
    """Pre-fetched LabWin tables, or the reason they cannot run.

    `tables is None` and `unavailable is False` means the reader is not wired
    (replay, F2-shaped env): gates are skipped, never blocking. `unavailable`
    is a failed read of a wired reader: derive, unless `report_only`.
    """

    tables: GateTables | None = None
    unavailable: bool = False
    report_only: bool = False


@dataclass
class PolicyDecision:
    """What `decide()` chose. `brief` is the facts packet for compose;
    inbound maps `effects` onto outbox items and applies the rest."""

    acts: tuple[DialogueAct, ...]
    state_target: ConversationState | None = None
    effects: tuple[str, ...] = ()
    derive: bool = False
    reason: str = ""
    context_updates: dict = field(default_factory=dict)
    order_validated_data: dict | None = None
    request: RequestForm | None = None
    synthetic_extraction: dict | None = None
    brief: ReplyBrief | None = None


# What `decide()` can emit in each status. The boot gate
# `assert_acts_declared` checks this against `ALLOWED_ACTS`. Removing a row
# from `ALLOWED_ACTS` while this still lists it must refuse to boot.
DECLARED_POLICY_ACTS: dict[ConversationState, frozenset[type]] = {
    ConversationState.INICIO: frozenset(
        {AnswerFaq, AskSlot, ConfirmList, InvitePhoto, AckPhoto, Handoff, Refuse, Closing}
    ),
    ConversationState.COLLECTING: frozenset(
        {AnswerFaq, AskSlot, ConfirmList, InvitePhoto, AckPhoto, Handoff, Refuse, Closing}
    ),
    ConversationState.EXTRACTING: frozenset(
        {Waiting, AckPhoto, InvitePhoto, AskSlot, ConfirmList, Closing, Handoff, Refuse}
    ),
    ConversationState.READY: frozenset(
        {ConfirmList, AskSlot, Waiting, AckPhoto, AnswerFaq, Handoff, Refuse, InvitePhoto}
    ),
    ConversationState.WRITING: frozenset({Waiting, Closing, AckPhoto, Handoff, Refuse}),
    ConversationState.DONE: frozenset(
        {AnswerFaq, InvitePhoto, AckPhoto, AskSlot, ConfirmList, Closing, Handoff, Refuse}
    ),
}


def decide(
    proposal: TurnProposal | None,
    form_or_context: TurnForm,
    knowledge: Knowledge,
    gates: Gates,
) -> PolicyDecision:
    """Pure policy. Any unexpected exception becomes a generic handoff so the
    caller never has to invent a reply (AGENTS.md principle 3)."""
    form = form_or_context
    if proposal is not None:
        form = replace(form, proposal=proposal)
    try:
        decision = _Decide(form, knowledge, gates).run()
        if decision.request is None:
            decision.request = form.request
    except Exception as exc:  # noqa: BLE001 — fail closed
        decision = _handoff("generic", f"decide failed: {exc}")
    decision.brief = build_reply_brief(
        decision.acts,
        patient_text=form.text,
        particular_asked=particular_price_asked(form.text, form.proposal),
        first_touch=form.first_touch,
    )
    return decision


def extract_dni(text: str) -> str | None:
    """A 6–9 digit document number out of free text. Contiguous runs only."""
    candidates = set()
    for run in _DIGIT_RUN_RE.findall(text):
        digits = "".join(c for c in run if c.isdigit())
        if 6 <= len(digits) <= 9:
            candidates.add(digits)
    if len(candidates) == 1:
        return candidates.pop()
    return None


def match_sede(query: str, sedes: list[SedeConfig]) -> SedeConfig | None:
    """Resolve a free-text answer against the tenant's sedes. Ambiguous or
    unknown answers return None."""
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


def is_particular_reply(text: str) -> bool:
    q = normalize(text)
    if "particular" in q:
        return True
    if q in ("no", "ninguna", "ninguna obra social", "ninguna prepaga", "sin obra social"):
        return True
    return ("no tengo" in q or "no cuento con" in q) and any(
        word in q for word in ("obra", "social", "prepaga", "cobertura")
    )


_PRICE_HINTS = ("valor", "precio", "cuanto", "cuesta", "costo", "importe")


def particular_price_asked(text: str | None, proposal: TurnProposal | None) -> bool:
    """True when this message asks what it costs as particular.

    Distinct from `is_particular_reply` (settling how they pay). Haiku's
    `entities.particular` on a coverage FAQ counts; so do price words plus
    "particular" in the text. We do not have a price today — the brief
    carries `particular_price=null`.
    """
    q = normalize(text or "")
    haiku_particular = proposal is not None and proposal.entities.particular is True
    coverage_faq = proposal is not None and proposal.intent == TurnIntent.FAQ_COVERAGE
    if coverage_faq and haiku_particular:
        return True
    mentions_particular = "particular" in q or haiku_particular
    if not mentions_particular:
        return False
    return any(hint in q for hint in _PRICE_HINTS)


def match_correction(text: str) -> str | None:
    q = normalize(text)
    wants_sede = any(word in q for word in ("sede", "sucursal", "lugar", "direccion"))
    wants_dni = any(word in q for word in ("dni", "documento", "numero de documento"))
    if wants_sede and not wants_dni:
        return "sede"
    if wants_dni and not wants_sede:
        return "dni"
    return None


def pending_confirm(context: dict, field: str):
    pending = context.get(PENDING_CONFIRM_KEY) or {}
    if not isinstance(pending, dict) or pending.get("field") != field:
        return None
    return pending.get("value")


def dni_in_play(context: dict, scratchpad: Scratchpad) -> str | None:
    return scratchpad.value_of("dni", FactSource.STATED) or context.get("order_document_number")


def dni_last4(dni: str | None) -> str | None:
    if not dni:
        return None
    digits = "".join(c for c in str(dni) if c.isdigit())
    if len(digits) < 4:
        return None
    return digits[-4:]


def extraction_needs_retake(extraction: OrderExtraction) -> bool:
    return not extraction.is_medical_order or not extraction.practices


def coverage_dict(entry: CoverageEntry) -> dict:
    return {
        "name": entry.name,
        "conditions_text": entry.conditions_text,
        "requires_authorization": entry.requires_authorization,
        "order_validity_days": entry.order_validity_days,
    }


def _handoff(
    kind: str,
    reason: str,
    *,
    dossier: dict | None = None,
    context_updates: dict | None = None,
    mention: str | None = None,
) -> PolicyDecision:
    dossier = dict(dossier or {})
    if mention is not None:
        dossier["mention"] = mention
    return PolicyDecision(
        acts=(Handoff(reason=reason, dossier=dossier, kind=kind),),  # type: ignore[arg-type]
        derive=True,
        reason=reason,
        context_updates=context_updates or {},
    )


class _Decide:
    def __init__(self, form: TurnForm, knowledge: Knowledge, gates: Gates):
        self.form = form
        self.knowledge = knowledge
        self.gates = gates
        self.request = form.request if form.request is not None else RequestForm()
        if self.request.kind is not None:
            self.request.merge_scratchpad(form.facts)

    def _stamp(self, decision: PolicyDecision) -> PolicyDecision:
        if decision.derive and self.request.kind is not None:
            self.request.status = RequestStatus.HUMAN
        elif decision.state_target is not None:
            self._status_for(decision.state_target)
        if self.request.kind is not None:
            self.request.compute_needed()
        decision.request = self.request
        return decision

    def _status_for(self, state: ConversationState) -> None:
        mapping = {
            ConversationState.COLLECTING: RequestStatus.COLLECTING,
            ConversationState.EXTRACTING: RequestStatus.EXTRACTING,
            ConversationState.READY: RequestStatus.READY,
            ConversationState.WRITING: RequestStatus.WRITING,
            ConversationState.DONE: RequestStatus.DONE,
            ConversationState.INICIO: RequestStatus.NONE,
        }
        if state in mapping and self.request.kind is not None:
            self.request.status = mapping[state]

    def _child(self, form: TurnForm) -> _Decide:
        """Continue this turn with an updated form, same paper."""
        merged = replace(form, request=self.request)
        child = _Decide(merged, self.knowledge, self.gates)
        child.request = self.request
        return child

    def _skip_doctor(self) -> bool:
        return self.request.kind == RequestKind.ESTUDIO_SIN_ORDEN

    def _skip_photo_order(self) -> bool:
        return self.request.kind == RequestKind.ESTUDIO_SIN_ORDEN or self.request.is_particular()

    def run(self) -> PolicyDecision:
        kind = self.form.message_type
        if kind == "extraction_outcome":
            return self._stamp(self._extraction_outcome())
        if kind == "write_outcome":
            return self._stamp(self._write_outcome())
        if kind == "image":
            return self._stamp(self._image())
        if kind != "text" or not self.form.text:
            return self._stamp(PolicyDecision(acts=(Refuse(kind="unsupported"),)))
        injected = detect_injection(self.form.text)
        if injected:
            return self._stamp(PolicyDecision(acts=(Refuse(kind="injection"),)))
        state = self.form.state
        if state == ConversationState.EXTRACTING:
            return self._stamp(PolicyDecision(acts=(Waiting(kind="extracting"),)))
        if state == ConversationState.WRITING:
            return self._stamp(PolicyDecision(acts=(Waiting(kind="writing"),)))
        if state == ConversationState.READY:
            return self._stamp(self._confirmation_text())
        if state == ConversationState.COLLECTING:
            return self._stamp(self._collecting_text())
        return self._stamp(self._general_text())

    def _collecting_text(self) -> PolicyDecision:
        """Slot-filling while a request is open. The pending question is a
        hint, not a filter: a fact that arrived on the scratchpad this turn
        still advances the chain."""
        context = self.form.context
        pending = context.get("pending_question")
        if (
            pending_confirm(context, "insurer") is not None
            or pending
            in (
                "obra_social",
                "insurer",
            )
            or context.get("pending_insurer_candidates")
        ):
            return self._verifying_text()
        if pending_confirm(context, "dni") is not None or pending == "dni":
            return self._datos_text()
        if pending_confirm(context, "sede") is not None or pending == "sede":
            return self._sede_text()
        if pending in ("corregir", "correction"):
            return self._correccion_text()
        if pending == "practices":
            return self._practices_text()
        if self.request.kind == RequestKind.ORDER_PHOTO and not self.request.practices_list():
            decision = self._answer_in_general(
                no_order_hint=self.form.proposal is not None
                and self.form.proposal.entities.has_order is False
            )
            return replace(decision, state_target=ConversationState.COLLECTING)
        names: list[str] = []
        if self.form.proposal is not None:
            names = claimed_practice_names(list(self.form.proposal.entities.practices))
        blocked = self._match_named_practices(names) if names else None
        if blocked is not None:
            return blocked
        if is_particular_reply(self.form.text or "") or (
            self.form.proposal is not None and self.form.proposal.entities.particular is True
        ):
            return self._settle_particular(
                dni_in_play(self.form.context, self.form.facts), self.form.extraction
            )
        return self._advance_flow()

    def _practices_text(self) -> PolicyDecision:
        proposal = self.form.proposal
        names = (
            claimed_practice_names(list(proposal.entities.practices))
            if proposal is not None
            else []
        )
        text = (self.form.text or "").strip()
        if not names:
            if text and not detect_order_negation(text) and extract_dni(text) is None:
                names = claimed_practice_names([text])
        if not names and detect_order_negation(text):
            # They answered the has_order slot, not the study name. Keep asking
            # for the practice; do not treat the phrase as a Nomen miss.
            asked = self._interleave_faq(
                pending="¿Qué estudio te querés hacer?",
                reask=AskSlot(slot="practices", mode="open"),
                target=ConversationState.COLLECTING,
            )
            if asked is not None:
                return asked
            return PolicyDecision(
                acts=(AskSlot(slot="practices", mode="open"),),
                state_target=ConversationState.COLLECTING,
            )
        blocked = self._match_named_practices(names)
        if blocked is not None:
            return blocked
        if self.request.practices_list():
            return self._advance_flow()
        asked = self._interleave_faq(
            pending="¿Qué estudio te querés hacer?",
            reask=AskSlot(slot="practices", mode="open"),
            target=ConversationState.COLLECTING,
        )
        if asked is not None:
            return asked
        attempts = int(self.form.context.get("practice_attempts", 0)) + 1
        if attempts < MAX_ATTEMPTS["obra_social"]:
            return PolicyDecision(
                acts=(AskSlot(slot="practices", mode="open", invalid=True),),
                state_target=ConversationState.COLLECTING,
                context_updates={"practice_attempts": attempts},
            )
        return _handoff(
            "unmatched_practice",
            "practices not resolved after attempts",
            context_updates={"practice_attempts": 0, "pending_question": None},
        )

    # -- image / outbox -------------------------------------------------------

    def _image(self) -> PolicyDecision:
        if self.form.state == ConversationState.EXTRACTING:
            return PolicyDecision(acts=(AckPhoto(),))
        if self.form.media_id and self.knowledge.extraction_wired:
            if self.request.kind is None:
                self.request = request_from_scratchpad(
                    self.form.facts,
                    kind=RequestKind.ORDER_PHOTO,
                    status=RequestStatus.EXTRACTING,
                )
            else:
                self.request.kind = RequestKind.ORDER_PHOTO
                self.request.merge_scratchpad(self.form.facts)
                self._status_for(ConversationState.EXTRACTING)
            return PolicyDecision(
                acts=(AckPhoto(),),
                state_target=ConversationState.EXTRACTING,
                effects=("enqueue_extract",),
                context_updates={
                    "pending_insurer_candidates": [],
                    "pending_question": None,
                    PENDING_CONFIRM_KEY: None,
                },
            )
        return PolicyDecision(acts=(Refuse(kind="unprocessable_image"),))

    def _write_outcome(self) -> PolicyDecision:
        ctx = self.form.context
        if self.form.write_ok is False:
            return _handoff("write_failed", "labwin create order failed")
        sede = self._sede(ctx.get("order_sede_id") or self.request.slots.value_of("sede_id"))
        coverage = ctx.get("order_coverage") or {}
        self.request.confirm = ConfirmStatus.YES
        self._status_for(ConversationState.DONE)
        return PolicyDecision(
            acts=(
                Closing(
                    sede_name=sede.name if sede else "(sede pendiente)",
                    protocol_number=self.form.protocol_number,
                    coverage_name=coverage.get("name"),
                    conditions_text=coverage.get("conditions_text"),
                    requires_authorization=bool(coverage.get("requires_authorization")),
                    order_validity_days=coverage.get("order_validity_days"),
                    preparation=ctx.get("order_preparation") or self.knowledge.preparation,
                    opening_hours=sede.opening_hours if sede else None,
                ),
            ),
            state_target=ConversationState.DONE,
        )

    def _extraction_outcome(self) -> PolicyDecision:
        extraction = self.form.extraction
        if extraction is None:
            return _handoff(
                "pipeline_failure", "replay: no extraction data recovered for this photo"
            )
        context = self.form.context
        if extraction_needs_retake(extraction):
            attempts = int(context.get("order_photo_attempts", 0)) + 1
            if attempts < MAX_ATTEMPTS["foto"]:
                return PolicyDecision(
                    acts=(InvitePhoto(retake=True),),
                    state_target=ConversationState.COLLECTING,
                    context_updates={"order_photo_attempts": attempts},
                )
            return _handoff(
                "unreadable_photo",
                "order photo unreadable after 2 attempts",
                context_updates={"order_photo_attempts": 0},
            )
        return self._route_read_order(extraction)

    def _route_read_order(self, extraction: OrderExtraction) -> PolicyDecision:
        context = self.form.context
        scratchpad = self.form.facts
        dni = dni_in_play(context, scratchpad)
        insurer = (extraction.insurer_name or "").strip()
        if self.request.kind is None:
            self.request = request_from_scratchpad(
                scratchpad, kind=RequestKind.ORDER_PHOTO, status=RequestStatus.COLLECTING
            )
        self.request.merge_scratchpad(scratchpad)
        if not insurer:
            settled = self._coverage_from_scratchpad(scratchpad, extraction, dni)
            if settled is not None:
                return settled
            return PolicyDecision(
                acts=(AskSlot(slot="insurer", mode="open"),),
                state_target=ConversationState.COLLECTING,
                context_updates={
                    "pending_question": "obra_social",
                    "order_document_number": dni,
                    "order_photo_attempts": 0,
                },
            )
        match = self.form.insurer_match
        if match is not None and match.entry is not None:
            return self._settle_coverage(match.entry, dni, extraction)
        if match is not None and match.candidates:
            names = tuple(e.name for e in match.candidates)
            return PolicyDecision(
                acts=(
                    AskSlot(
                        slot="insurer",
                        mode="open",
                        candidates=names,
                        insurer_as_written=insurer,
                    ),
                ),
                state_target=ConversationState.COLLECTING,
                context_updates={
                    "pending_insurer_candidates": list(names),
                    "order_document_number": dni,
                    "order_photo_attempts": 0,
                    "candidate_attempts": 0,
                },
            )
        return _handoff(
            "insurer_unknown",
            "insurer not found in coverage sheet",
            dossier={"mention": insurer, "from_order": True},
            context_updates={"order_photo_attempts": 0},
        )

    def _coverage_from_scratchpad(
        self, scratchpad: Scratchpad, extraction: OrderExtraction, dni: str | None
    ) -> PolicyDecision | None:
        fact = scratchpad.get("insurer")
        entry = None
        if fact is not None:
            entry = resolve_insurer(list(self.knowledge.coverage), str(fact.value))
        if entry is not None and fact is not None and fact.source is not FactSource.INFERRED:
            return self._settle_coverage(entry, dni, extraction)
        if scratchpad.value_of("particular", FactSource.STATED) is True:
            return self._settle_particular(dni, extraction)
        if entry is not None:
            return PolicyDecision(
                acts=(AskSlot(slot="insurer", mode="confirm_inferred", inferred_label=entry.name),),
                state_target=ConversationState.COLLECTING,
                context_updates={
                    "pending_question": "obra_social",
                    "order_document_number": dni,
                    "order_photo_attempts": 0,
                    PENDING_CONFIRM_KEY: {"field": "insurer", "value": entry.name},
                },
            )
        return None

    def _ask_insurer_slot(self, extraction: OrderExtraction | None) -> PolicyDecision:
        scratchpad = self.form.facts
        fact = scratchpad.get("insurer")
        entry = None
        if fact is not None:
            entry = resolve_insurer(list(self.knowledge.coverage), str(fact.value))
        dni = dni_in_play(self.form.context, scratchpad)
        if entry is not None and fact is not None and fact.source is not FactSource.INFERRED:
            extraction = extraction or self._extraction_for_gates()
            if extraction is not None:
                return self._settle_coverage(entry, dni, extraction)
        if scratchpad.value_of("particular", FactSource.STATED) is True:
            return self._settle_particular(dni, extraction)
        if entry is not None:
            return PolicyDecision(
                acts=(AskSlot(slot="insurer", mode="confirm_inferred", inferred_label=entry.name),),
                state_target=ConversationState.COLLECTING,
                context_updates={
                    "pending_question": "obra_social",
                    PENDING_CONFIRM_KEY: {"field": "insurer", "value": entry.name},
                    "deviation_count": 0,
                },
            )
        return PolicyDecision(
            acts=(AskSlot(slot="insurer", mode="open"),),
            state_target=ConversationState.COLLECTING,
            context_updates={"pending_question": "obra_social", "deviation_count": 0},
        )

    # -- coverage settlement + gates ------------------------------------------

    def _settle_coverage(
        self, entry: CoverageEntry, dni: str | None, extraction: OrderExtraction
    ) -> PolicyDecision:
        persistence = {
            "order_coverage": coverage_dict(entry),
            "order_document_number": dni,
            "order_photo_attempts": 0,
            "pending_question": None,
            "pending_insurer_candidates": [],
            PENDING_CONFIRM_KEY: None,
        }
        self.request.slots.record("coverage", entry.name, FactSource.STATED)
        self.request.slots.record("particular", False, FactSource.STATED)
        extraction = extraction or self._extraction_for_gates()
        report: GatesReport | None = None
        if self.gates.unavailable:
            if not self.gates.report_only:
                return _handoff(
                    "gates_unavailable", "gate tables unavailable", context_updates=persistence
                )
        elif self.gates.tables is not None:
            report = run_gates(
                extraction,
                entry,
                nomen_rows=self.gates.tables.nomen,
                obrasoc_rows=self.gates.tables.obrasoc,
                medicos_rows=self.gates.tables.medicos,
                skip_doctor=self._skip_doctor(),
                skip_photo_order=self._skip_photo_order(),
            )
            if report.critical and not self.gates.report_only:
                return PolicyDecision(
                    acts=(
                        Handoff(
                            reason=f"critical gate finding: {report.findings}", kind="gates_failed"
                        ),
                    ),
                    derive=True,
                    reason=f"critical gate finding: {report.findings}",
                    context_updates=persistence,
                    order_validated_data=report.validated_data,
                )
        if report is not None:
            persistence["order_validated_data"] = report.validated_data
        merged_form = replace(self.form, context={**self.form.context, **persistence})
        decision = self._child(merged_form)._advance_flow(extraction=extraction)
        combined = dict(persistence)
        combined.update(decision.context_updates)
        return PolicyDecision(
            acts=decision.acts,
            state_target=decision.state_target,
            effects=decision.effects,
            derive=decision.derive,
            reason=decision.reason,
            context_updates=combined,
            order_validated_data=report.validated_data if report is not None else None,
        )

    def _settle_particular(
        self, dni: str | None, extraction: OrderExtraction | None
    ) -> PolicyDecision:
        persistence = {
            "order_coverage": {"name": "PARTICULAR", "particular": True},
            "order_document_number": dni,
            "order_photo_attempts": 0,
            "pending_question": None,
            "pending_insurer_candidates": [],
            PENDING_CONFIRM_KEY: None,
        }
        self.request.slots.record("particular", True, FactSource.STATED)
        extraction = extraction or self._extraction_for_gates()
        report: GatesReport | None = None
        if self.gates.unavailable:
            if not self.gates.report_only:
                return _handoff(
                    "gates_unavailable", "gate tables unavailable", context_updates=persistence
                )
        elif self.gates.tables is not None and extraction is not None and extraction.practices:
            report = run_gates(
                extraction,
                None,
                nomen_rows=self.gates.tables.nomen,
                obrasoc_rows=self.gates.tables.obrasoc,
                medicos_rows=self.gates.tables.medicos,
                particular=True,
                skip_doctor=self._skip_doctor(),
                skip_photo_order=True,
            )
            if report.critical and not self.gates.report_only:
                return PolicyDecision(
                    acts=(
                        Handoff(
                            reason=f"critical gate finding: {report.findings}", kind="gates_failed"
                        ),
                    ),
                    derive=True,
                    reason=f"critical gate finding: {report.findings}",
                    context_updates=persistence,
                    order_validated_data=report.validated_data,
                )
        if report is not None:
            persistence["order_validated_data"] = report.validated_data
        merged_form = replace(self.form, context={**self.form.context, **persistence})
        decision = self._child(merged_form)._advance_flow(extraction=extraction)
        combined = dict(persistence)
        combined.update(decision.context_updates)
        return PolicyDecision(
            acts=decision.acts,
            state_target=decision.state_target,
            effects=decision.effects,
            derive=decision.derive,
            reason=decision.reason,
            context_updates=combined,
            order_validated_data=report.validated_data if report is not None else None,
        )

    def _extraction_for_gates(self) -> OrderExtraction | None:
        if self.form.extraction is not None:
            return self.form.extraction
        practices: list[ExtractedPractice] = []
        for item in self.request.slots.value_of("practices") or []:
            if isinstance(item, str) and item.strip():
                practices.append(ExtractedPractice(name=item.strip()))
            elif isinstance(item, dict):
                name = (item.get("name") or item.get("as_written") or "").strip()
                if name:
                    practices.append(
                        ExtractedPractice(name=name, abbreviation=item.get("abbreviation"))
                    )
        if not practices:
            return None
        dni = self.request.slots.value_of("dni") or self.form.context.get("order_document_number")
        return OrderExtraction(
            is_medical_order=self.request.kind != RequestKind.ESTUDIO_SIN_ORDEN,
            document_number=str(dni) if dni else None,
            practices=practices,
        )

    def _synthetic_extraction_dump(self) -> dict | None:
        extraction = self._extraction_for_gates()
        return extraction.model_dump() if extraction is not None else None

    def _match_named_practices(self, names: list[str]) -> PolicyDecision | None:
        """Match chat-named studies to Nomen. None means they landed on the
        paper (or there is nothing to match yet). A decision is a handoff.

        Categories and order-negation phrases are stripped first (ADR 0037).
        Unmatched names never become a catalog claim: the patient is derived
        with the existing `unmatched_practice` copy. Matched rows are written
        onto the request only when a request is already open — general chat
        may match so Haiku can name the study, without opening a pedido.
        """
        cleaned = claimed_practice_names([str(n) for n in names])
        if not cleaned:
            return None
        if self.gates.unavailable and not self.gates.report_only:
            return _handoff("gates_unavailable", "gate tables unavailable")
        if self.gates.tables is None:
            if self.request.kind is not None:
                self.request.slots.record("practices", cleaned, FactSource.STATED)
            return None
        matches = match_practices(cleaned, self.gates.tables.nomen)
        if matches.unmatched:
            return _handoff(
                "unmatched_practice",
                "practice not found in Nomen",
                dossier={
                    "unmatched": list(matches.unmatched),
                    "matched": [m.as_written for m in matches.matched],
                },
            )
        if not matches.matched:
            return None
        value = [
            {
                "as_written": m.as_written,
                "abbreviation": m.abbreviation,
                "codigo": m.codigo,
                "name": m.name,
            }
            for m in matches.matched
        ]
        if self.request.kind is not None:
            self.request.slots.record("practices", value, FactSource.STATED)
        return None

    # -- wizard text answers --------------------------------------------------

    def _verifying_text(self) -> PolicyDecision:
        text = self.form.text or ""
        context = self.form.context
        extraction = self.form.extraction
        pending = pending_confirm(context, "insurer")
        extraction = extraction or self._extraction_for_gates()
        if pending is not None:
            answer = normalize(text)
            if answer in _CONFIRM_YES:
                entry = resolve_insurer(list(self.knowledge.coverage), str(pending))
                if entry is not None:
                    if extraction is None or not extraction.practices:
                        return PolicyDecision(
                            acts=(AskSlot(slot="practices", mode="open"),),
                            state_target=ConversationState.COLLECTING,
                            context_updates={
                                "pending_question": "practices",
                                PENDING_CONFIRM_KEY: None,
                            },
                        )
                    cleared = replace(self.form, context={**context, PENDING_CONFIRM_KEY: None})
                    return self._child(cleared)._settle_coverage(
                        entry, dni_in_play(cleared.context, cleared.facts), extraction
                    )
            if answer in _CONFIRM_NO:
                scratchpad = load_scratchpad(context)
                scratchpad.forget("insurer")
                return PolicyDecision(
                    acts=(AskSlot(slot="insurer", mode="open"),),
                    state_target=ConversationState.COLLECTING,
                    context_updates={
                        "pending_question": "obra_social",
                        PENDING_CONFIRM_KEY: None,
                        SCRATCHPAD_KEY: scratchpad.as_context(),
                    },
                )

        candidates = context.get("pending_insurer_candidates") or []
        if candidates:
            if self.knowledge.coverage_unavailable:
                return _handoff("generic", "coverage unavailable during disambiguation")
            by_name = {e.name: e for e in self.knowledge.coverage}
            candidate_entries = [by_name[name] for name in candidates if name in by_name]
            entry = match_candidate(candidate_entries, text)
            if entry is not None:
                if extraction is None or not extraction.practices:
                    return PolicyDecision(
                        acts=(AskSlot(slot="practices", mode="open"),),
                        state_target=ConversationState.COLLECTING,
                        context_updates={"pending_question": "practices"},
                    )
                return self._settle_coverage(
                    entry, dni_in_play(context, self.form.facts), extraction
                )
            asked = self._interleave_faq(
                pending="¿Cuál de estas es tu obra social?",
                reask=AskSlot(
                    slot="insurer",
                    candidates=tuple(e.name for e in candidate_entries),
                    insurer_as_written=text,
                ),
                target=ConversationState.COLLECTING,
            )
            if asked is not None:
                return asked
            attempts = int(context.get("candidate_attempts", 0)) + 1
            if attempts < MAX_ATTEMPTS["obra_social"]:
                return PolicyDecision(
                    acts=(
                        AskSlot(
                            slot="insurer",
                            candidates=tuple(e.name for e in candidate_entries),
                            insurer_as_written=text,
                        ),
                    ),
                    state_target=ConversationState.COLLECTING,
                    context_updates={"candidate_attempts": attempts},
                )
            return _handoff(
                "candidate_unresolved",
                "candidate not resolved after 3 attempts",
                context_updates={
                    "pending_insurer_candidates": [],
                    "pending_question": None,
                    "candidate_attempts": 0,
                },
            )

        if is_particular_reply(text):
            return self._settle_particular(dni_in_play(context, self.form.facts), extraction)
        if self.knowledge.coverage_unavailable:
            return _handoff("generic", "coverage unavailable")
        match = match_insurer(list(self.knowledge.coverage), text)
        if match is not None and match.entry is not None:
            if extraction is None or not extraction.practices:
                return PolicyDecision(
                    acts=(AskSlot(slot="practices", mode="open"),),
                    state_target=ConversationState.COLLECTING,
                    context_updates={"pending_question": "practices"},
                )
            return self._settle_coverage(
                match.entry, dni_in_play(context, self.form.facts), extraction
            )
        if match is not None and match.candidates:
            names = tuple(e.name for e in match.candidates)
            return PolicyDecision(
                acts=(AskSlot(slot="insurer", candidates=names, insurer_as_written=text),),
                state_target=ConversationState.COLLECTING,
                context_updates={
                    "pending_insurer_candidates": list(names),
                    "candidate_attempts": 0,
                },
            )
        return _handoff(
            "insurer_unknown",
            "insurer not found in coverage sheet",
            mention=text,
            context_updates={"pending_question": None},
        )

    def _datos_text(self) -> PolicyDecision:
        text = self.form.text or ""
        context = self.form.context
        sede_id = context.get("order_sede_id")
        pending = pending_confirm(context, "dni")
        if pending is not None:
            answer = normalize(text)
            if answer in _CONFIRM_YES:
                return self._accept_dni(sede_id, str(pending))
            if answer in _CONFIRM_NO:
                scratchpad = load_scratchpad(context)
                scratchpad.forget("dni")
                return PolicyDecision(
                    acts=(AskSlot(slot="dni", mode="open"),),
                    state_target=ConversationState.COLLECTING,
                    context_updates={
                        "pending_question": "dni",
                        PENDING_CONFIRM_KEY: None,
                        SCRATCHPAD_KEY: scratchpad.as_context(),
                    },
                )
        dni = extract_dni(text)
        if dni is None:
            asked = self._interleave_faq(
                pending="¿Me pasás tu DNI?",
                reask=AskSlot(slot="dni", mode="open"),
                target=ConversationState.COLLECTING,
            )
            if asked is not None:
                return asked
            attempts = int(context.get("dni_attempts", 0)) + 1
            if attempts < MAX_ATTEMPTS["dni"]:
                return PolicyDecision(
                    acts=(AskSlot(slot="dni", mode="open", invalid=True),),
                    state_target=ConversationState.COLLECTING,
                    context_updates={"dni_attempts": attempts},
                )
            return _handoff(
                "dni_give_up",
                "dni not resolved after 2 attempts",
                context_updates={"dni_attempts": 0, "pending_question": None},
            )
        return self._accept_dni(sede_id, dni)

    def _accept_dni(self, sede_id, dni: str) -> PolicyDecision:
        scratchpad = load_scratchpad(self.form.context)
        scratchpad.record("dni", dni, FactSource.STATED, correction=True)
        given = {
            "order_document_number": dni,
            "dni_attempts": 0,
            PENDING_CONFIRM_KEY: None,
            SCRATCHPAD_KEY: scratchpad.as_context(),
        }
        merged = replace(
            self.form,
            context={**self.form.context, **given},
            facts=scratchpad,
        )
        self.request.slots.record("dni", dni, FactSource.STATED, correction=True)
        decision = self._child(merged)._after_dni(sede_id, dni)
        return replace(decision, context_updates={**given, **decision.context_updates})

    def _sede_text(self) -> PolicyDecision:
        text = self.form.text or ""
        context = self.form.context
        pending = pending_confirm(context, "sede")
        if pending is not None:
            answer = normalize(text)
            confirmed = self._sede(pending)
            if answer in _CONFIRM_YES and confirmed is not None:
                return self._accept_sede(confirmed)
            if answer in _CONFIRM_NO:
                scratchpad = load_scratchpad(context)
                scratchpad.forget("sede")
                return PolicyDecision(
                    acts=(AskSlot(slot="sede", mode="open", sede_names=self._sedes_names()),),
                    state_target=ConversationState.COLLECTING,
                    context_updates={
                        "pending_question": "sede",
                        PENDING_CONFIRM_KEY: None,
                        SCRATCHPAD_KEY: scratchpad.as_context(),
                    },
                )
        sede = match_sede(text, self._sedes())
        if sede is None:
            asked = self._interleave_faq(
                pending="¿En qué sede te atendés?",
                reask=AskSlot(slot="sede", mode="open", sede_names=self._sedes_names()),
                target=ConversationState.COLLECTING,
            )
            if asked is not None:
                return asked
            attempts = int(context.get("sede_attempts", 0)) + 1
            if attempts < MAX_ATTEMPTS["sede"]:
                return PolicyDecision(
                    acts=(
                        AskSlot(
                            slot="sede", mode="open", invalid=True, sede_names=self._sedes_names()
                        ),
                    ),
                    state_target=ConversationState.COLLECTING,
                    context_updates={"sede_attempts": attempts},
                )
            return _handoff(
                "sede_give_up",
                "sede not resolved after 2 attempts",
                context_updates={"sede_attempts": 0, "pending_question": None},
            )
        return self._accept_sede(sede)

    def _accept_sede(self, sede: SedeConfig) -> PolicyDecision:
        scratchpad = load_scratchpad(self.form.context)
        scratchpad.record("sede", sede.id, FactSource.STATED, correction=True)
        chosen = {
            "order_sede_id": sede.id,
            "sede_attempts": 0,
            PENDING_CONFIRM_KEY: None,
            SCRATCHPAD_KEY: scratchpad.as_context(),
        }
        merged = replace(self.form, context={**self.form.context, **chosen}, facts=scratchpad)
        self.request.slots.record("sede_id", sede.id, FactSource.STATED, correction=True)
        decision = self._child(merged)._advance_flow()
        return replace(decision, context_updates={**chosen, **decision.context_updates})

    def _confirmation_text(self) -> PolicyDecision:
        text = self.form.text or ""
        context = self.form.context
        extraction = self.form.extraction
        q = normalize(text)
        if q in _CONFIRM_YES:
            sede_id = context.get("order_sede_id") or self.request.slots.value_of("sede_id")
            if sede_id is None:
                return _handoff(
                    "generic",
                    "no stored sede to write",
                    context_updates={"pending_question": None},
                )
            order_id = self.form.order_id
            synthetic = None
            if order_id is None:
                synthetic = self._synthetic_extraction_dump()
                if synthetic is None:
                    return _handoff(
                        "generic",
                        "no stored order to write",
                        context_updates={"pending_question": None},
                    )
            self.request.confirm = ConfirmStatus.YES
            self._status_for(ConversationState.WRITING)
            return PolicyDecision(
                acts=(Waiting(kind="writing"),),
                state_target=ConversationState.WRITING,
                effects=("enqueue_write",),
                context_updates={"pending_question": None, "order_sede_id": sede_id},
                synthetic_extraction=synthetic,
                order_validated_data=context.get("order_validated_data"),
            )
        if q in _CONFIRM_NO:
            return PolicyDecision(
                acts=(AskSlot(slot="correction", mode="open"),),
                state_target=ConversationState.COLLECTING,
                context_updates={"confirm_attempts": 0, "correct_attempts": 0},
            )
        moved = self.form.stated_now("sede")
        if moved is not None and moved != context.get("order_sede_id"):
            sede = self._sede(moved)
            if sede is not None:
                confirm = self._confirm_list(extraction, sede_name=sede.name)
                confirm = replace(confirm, note="sede_changed")
                return PolicyDecision(
                    acts=(confirm,),
                    state_target=ConversationState.READY,
                    context_updates={
                        "order_sede_id": sede.id,
                        "confirm_attempts": 0,
                        PENDING_CONFIRM_KEY: None,
                    },
                )
        asked = self._interleave_faq(
            pending="¿Confirmo el alta?",
            reask=self._confirm_list(extraction),
            target=ConversationState.READY,
        )
        if asked is not None:
            return asked
        attempts = int(context.get("confirm_attempts", 0)) + 1
        if attempts < MAX_ATTEMPTS["confirmar"]:
            return PolicyDecision(
                acts=(self._confirm_list(extraction, unclear=True),),
                state_target=ConversationState.READY,
                context_updates={"confirm_attempts": attempts},
            )
        return _handoff(
            "confirm_declined",
            "write confirmation unclear after 3 attempts",
            context_updates={"pending_question": None, "confirm_attempts": 0},
        )

    def _correccion_text(self) -> PolicyDecision:
        text = self.form.text or ""
        context = self.form.context
        field = match_correction(text)
        if field is None:
            asked = self._interleave_faq(
                pending="¿Qué querrías cambiar: la sede o el DNI?",
                reask=AskSlot(slot="correction", mode="open"),
                target=ConversationState.COLLECTING,
            )
            if asked is not None:
                return asked
            attempts = int(context.get("correct_attempts", 0)) + 1
            if attempts < MAX_ATTEMPTS["corregir"]:
                return PolicyDecision(
                    acts=(AskSlot(slot="correction", mode="open", invalid=True),),
                    state_target=ConversationState.COLLECTING,
                    context_updates={"correct_attempts": attempts},
                )
            return _handoff(
                "correction_give_up",
                "correction field not resolved after 3 attempts",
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
        merged = replace(self.form, context={**context, **dropped}, facts=scratchpad)
        if field == "sede":
            self.request.slots.forget("sede_id")
        else:
            self.request.slots.forget("dni")
        self.request.confirm = ConfirmStatus.PENDING
        decision = self._child(merged)._advance_flow()
        return replace(decision, context_updates={**dropped, **decision.context_updates})

    # -- chain: sede → dni → confirm ------------------------------------------

    def _advance_flow(self, extraction: OrderExtraction | None = None) -> PolicyDecision:
        context = self.form.context
        scratchpad = self.form.facts
        self.request.merge_scratchpad(scratchpad)
        if context.get("order_sede_id") and self.request.slots.value_of("sede_id") is None:
            self.request.slots.record("sede_id", context["order_sede_id"], FactSource.STATED)
        if context.get("order_document_number") and self.request.slots.value_of("dni") is None:
            self.request.slots.record(
                "dni", context["order_document_number"], FactSource.FROM_ORDER
            )
        needed = self.request.compute_needed()
        if "practices" in needed:
            if self.request.kind == RequestKind.ORDER_PHOTO:
                return PolicyDecision(
                    acts=(InvitePhoto(),),
                    state_target=ConversationState.COLLECTING,
                    context_updates={"pending_question": "foto", "deviation_count": 0},
                )
            return PolicyDecision(
                acts=(AskSlot(slot="practices", mode="open"),),
                state_target=ConversationState.COLLECTING,
                context_updates={"pending_question": "practices", "deviation_count": 0},
            )
        if "insurer" in needed:
            return self._ask_insurer_slot(extraction)
        filled: dict = {}
        sede_id = context.get("order_sede_id") or self.request.slots.value_of("sede_id")
        if sede_id is None:
            remembered = self._remembered_sede(scratchpad)
            if remembered is not None:
                sede, source = remembered
                if source is FactSource.INFERRED:
                    return PolicyDecision(
                        acts=(
                            AskSlot(
                                slot="sede",
                                mode="confirm_inferred",
                                inferred_label=sede.name,
                            ),
                        ),
                        state_target=ConversationState.COLLECTING,
                        context_updates={
                            "pending_question": "sede",
                            "deviation_count": 0,
                            PENDING_CONFIRM_KEY: {"field": "sede", "value": sede.id},
                        },
                    )
                sede_id = sede.id
                filled["order_sede_id"] = sede.id
        if sede_id is None:
            return PolicyDecision(
                acts=(AskSlot(slot="sede", mode="open", sede_names=self._sedes_names()),),
                state_target=ConversationState.COLLECTING,
                context_updates={
                    "pending_question": "sede",
                    "deviation_count": 0,
                    PENDING_CONFIRM_KEY: None,
                },
            )
        dni = dni_in_play(context, scratchpad)
        if dni is None:
            inferred = scratchpad.value_of("dni", FactSource.INFERRED)
            if inferred:
                last4 = dni_last4(str(inferred)) or "????"
                return PolicyDecision(
                    acts=(AskSlot(slot="dni", mode="confirm_inferred", inferred_label=last4),),
                    state_target=ConversationState.COLLECTING,
                    context_updates={
                        "pending_question": "dni",
                        "order_sede_id": sede_id,
                        "deviation_count": 0,
                        PENDING_CONFIRM_KEY: {"field": "dni", "value": inferred},
                        **filled,
                    },
                )
            return PolicyDecision(
                acts=(AskSlot(slot="dni", mode="open"),),
                state_target=ConversationState.COLLECTING,
                context_updates={
                    "pending_question": "dni",
                    "order_sede_id": sede_id,
                    "deviation_count": 0,
                    PENDING_CONFIRM_KEY: None,
                    **filled,
                },
            )
        decision = self._after_dni(sede_id, dni, extraction=extraction)
        return replace(decision, context_updates={**filled, **decision.context_updates})

    def _after_dni(
        self,
        sede_id,
        dni: str,
        extraction: OrderExtraction | None = None,
    ) -> PolicyDecision:
        sede = self._sede(sede_id)
        extraction = extraction if extraction is not None else self.form.extraction
        context_updates = {
            "order_preparation": self.knowledge.preparation,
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
        if self.knowledge.write_path_wired:
            self.request.confirm = ConfirmStatus.PENDING
            self._status_for(ConversationState.READY)
            return PolicyDecision(
                acts=(
                    self._confirm_list(extraction, sede_name=sede.name if sede else None, dni=dni),
                ),
                state_target=ConversationState.READY,
                context_updates={**context_updates, "pending_question": "confirmar"},
            )
        coverage = self.form.context.get("order_coverage") or {}
        return PolicyDecision(
            acts=(
                Closing(
                    sede_name=sede.name if sede else "(sede pendiente)",
                    coverage_name=coverage.get("name"),
                    conditions_text=coverage.get("conditions_text"),
                    requires_authorization=bool(coverage.get("requires_authorization")),
                    order_validity_days=coverage.get("order_validity_days"),
                    preparation=self.knowledge.preparation,
                    opening_hours=sede.opening_hours if sede else None,
                ),
            ),
            state_target=ConversationState.INICIO,
            context_updates=context_updates,
        )

    def _confirm_list(
        self,
        extraction: OrderExtraction | None,
        *,
        sede_name: str | None = None,
        dni: str | None = None,
        unclear: bool = False,
    ) -> ConfirmList:
        names = tuple(
            practice.name.strip()
            for practice in (extraction.practices if extraction is not None else [])
            if practice.name and practice.name.strip()
        )
        from_order = True
        unread = 0
        if extraction is not None:
            unread = int(extraction.unread_practice_count or 0)
        if not names:
            names = tuple(self.request.practices_list())
            from_order = self.request.kind != RequestKind.ESTUDIO_SIN_ORDEN
        if sede_name is None:
            sede = self._sede(
                self.form.context.get("order_sede_id") or self.request.slots.value_of("sede_id")
            )
            sede_name = sede.name if sede else None
        if dni is None:
            dni = dni_in_play(self.form.context, self.form.facts) or self.request.slots.value_of(
                "dni"
            )
        return ConfirmList(
            practices=names,
            sede=sede_name,
            dni_last4=dni_last4(dni),
            unread_count=unread,
            unclear=unclear,
            from_order=from_order,
        )

    # -- general chat ---------------------------------------------------------

    def _general_text(self) -> PolicyDecision:
        text = self.form.text or ""
        state = self.form.state
        proposal = self.form.proposal
        no_order_hint = proposal is not None and proposal.entities.has_order is False
        stay = (
            ConversationState.DONE if state == ConversationState.DONE else ConversationState.INICIO
        )
        # Dual (ADR 0042): named study + hours/weekday → hours FAQ, keep the
        # name on the scratchpad, stay INICIO. Not a photo, not sin-orden.
        if state in (ConversationState.INICIO, ConversationState.DONE) and self._hours_with_study():
            if self.knowledge.tenant is None:
                return _handoff("generic", "llm or tenant config not available")
            return PolicyDecision(acts=(self._hours_faq(),), state_target=stay)
        named = self._practices_named_this_turn()
        wants_sin_orden = detect_order_negation(text) or (
            proposal is not None
            and (
                proposal.intent == TurnIntent.ESTUDIO_SIN_ORDEN
                or (proposal.entities.has_order is False and bool(named))
            )
        )
        if (
            state
            in (ConversationState.INICIO, ConversationState.DONE, ConversationState.COLLECTING)
            and wants_sin_orden
            and not self._answering_pending_slot()
        ):
            return self._open_sin_orden()
        if state in (ConversationState.INICIO, ConversationState.DONE):
            wants_photo = (
                proposal is not None
                and proposal.intent == TurnIntent.ORDER_PHOTO
                and not no_order_hint
                and not detect_order_negation(text)
            )
            if wants_photo:
                self.request = request_from_scratchpad(
                    self.form.facts,
                    kind=RequestKind.ORDER_PHOTO,
                    status=RequestStatus.COLLECTING,
                )
                return PolicyDecision(
                    acts=(InvitePhoto(),),
                    state_target=ConversationState.COLLECTING,
                )
        if state not in LLM_STATES and state != ConversationState.COLLECTING:
            return _handoff("generic", f"unexpected state {state}")
        if self.knowledge.tenant is None:
            return _handoff("generic", "llm or tenant config not available")
        return self._answer_in_general(no_order_hint=no_order_hint)

    def _open_sin_orden(self) -> PolicyDecision:
        self.request = request_from_scratchpad(
            self.form.facts,
            kind=RequestKind.ESTUDIO_SIN_ORDEN,
            status=RequestStatus.COLLECTING,
        )
        names = claimed_practice_names(self.request.practices_list())
        this_turn = self._practices_named_this_turn()
        if this_turn:
            names = this_turn
        blocked = self._match_named_practices(names)
        if blocked is not None:
            return blocked
        particular = self.form.facts.value_of("particular", FactSource.STATED) is True
        if self.form.proposal is not None and self.form.proposal.entities.particular is True:
            particular = True
        if particular or is_particular_reply(self.form.text or ""):
            return self._settle_particular(dni_in_play(self.form.context, self.form.facts), None)
        return self._advance_flow()

    def _answer_in_general(self, *, no_order_hint: bool) -> PolicyDecision:
        proposal = self.form.proposal
        intent = proposal.intent if proposal is not None else None
        stay = (
            ConversationState.DONE
            if self.form.state == ConversationState.DONE
            else ConversationState.INICIO
        )
        if intent == TurnIntent.HUMAN:
            return _handoff("generic", "llm intent pedir_humano")
        if intent == TurnIntent.OUT_OF_SCOPE:
            return PolicyDecision(acts=(Refuse(kind="out_of_scope"),), state_target=stay)
        if intent == TurnIntent.FAQ_HOURS or self._hours_with_study():
            return PolicyDecision(acts=(self._hours_faq(),), state_target=stay)
        if intent == TurnIntent.FAQ_COVERAGE:
            return self._policy_for_coverage_faq(stay)
        if intent == TurnIntent.FAQ_PREP:
            return PolicyDecision(acts=(self._prep_faq(),), state_target=stay)
        payload: dict = {
            "patient_text": self.form.text,
            "no_order_hint": no_order_hint,
        }
        # Match-before-claim (ADR 0037): Haiku may only name a study that
        # Nomen already recognised. An unmatched name uses the existing
        # unmatched_practice handoff; a category never reaches this list.
        named = self._practices_named_this_turn()
        if named:
            blocked = self._match_named_practices(named)
            if blocked is not None:
                return blocked
            catalog = self._matched_practice_labels(named)
            if catalog:
                payload["matched_practices"] = catalog
        return PolicyDecision(
            acts=(AnswerFaq(kind="general", payload=payload),),
            state_target=stay,
        )

    def _practices_named_this_turn(self) -> list[str]:
        if self.form.proposal is None:
            return []
        return claimed_practice_names(list(self.form.proposal.entities.practices))

    def _practices_in_play(self) -> list[str]:
        """Studies named this turn, else already on the scratchpad/paper.

        Dual hours+study (ADR 0042) must see a name from either place. Saving
        the string is enough; this is not a Nomen match and does not claim
        "hacemos X".
        """
        names = self._practices_named_this_turn()
        if names:
            return names
        raw = self.form.facts.value_of("practices")
        if isinstance(raw, list):
            names = claimed_practice_names([str(n) for n in raw])
            if names:
                return names
        return claimed_practice_names(self.request.practices_list())

    def _hours_with_study(self) -> bool:
        """Named study + hours question or a weekday. Hours wins; no request."""
        if not self._practices_in_play():
            return False
        proposal = self.form.proposal
        if proposal is not None and proposal.intent == TurnIntent.FAQ_HOURS:
            return True
        return named_weekday(self.form.text or "") is not None

    def _answering_pending_slot(self) -> bool:
        """A slot question is on the table. "No tengo orden" then only fills
        `has_order`; it does not open a new sin-orden request (ADR 0037)."""
        return bool(self.form.context.get("pending_question"))

    def _matched_practice_labels(self, names: list[str]) -> list[str]:
        if self.gates.tables is None:
            return []
        matches = match_practices(claimed_practice_names(names), self.gates.tables.nomen)
        return [m.name or m.as_written for m in matches.matched]

    def _hours_faq(self) -> AnswerFaq:
        mention = None
        if self.form.proposal is not None:
            mention = self.form.proposal.entities.sede_mention
        sede = match_sede(mention or self.form.text or "", self._sedes())
        weekday = named_weekday(self.form.text or "")
        if weekday:
            return self._hours_faq_for_weekday(weekday, sede)
        if sede is not None:
            return AnswerFaq(
                kind="hours",
                payload={"sede_name": sede.name, "hours": sede.opening_hours or ""},
            )
        rows = [{"sede_name": s.name, "hours": s.opening_hours or ""} for s in self._sedes()]
        return AnswerFaq(kind="hours", payload={"sedes": rows})

    def _hours_faq_for_weekday(self, weekday: str, sede: SedeConfig | None) -> AnswerFaq:
        """Only sedes whose curated hours include this weekday. Inherit text."""
        open_rows: list[dict[str, str]] = []
        for branch in self._sedes():
            clause = hours_clause_for_day(branch.opening_hours or "", weekday)
            if clause is None:
                continue
            open_rows.append({"sede_name": branch.name, "hours": hours_span(clause) or clause})
        if sede is not None:
            narrowed = [row for row in open_rows if row["sede_name"] == sede.name]
            if narrowed:
                open_rows = narrowed
        return AnswerFaq(kind="hours", payload={"weekday": weekday, "sedes": open_rows})

    def _policy_for_coverage_faq(
        self,
        state_target: ConversationState,
        *,
        context_updates: dict | None = None,
    ) -> PolicyDecision:
        act = self._coverage_faq()
        updates = context_updates or {}
        if isinstance(act, Handoff):
            return PolicyDecision(
                acts=(act,),
                state_target=state_target,
                derive=True,
                reason=act.reason,
                context_updates=updates,
            )
        if isinstance(act, AnswerFaq):
            act = replace(
                act,
                payload={
                    **act.payload,
                    "particular_asked": particular_price_asked(self.form.text, self.form.proposal),
                },
            )
        return PolicyDecision(acts=(act,), state_target=state_target, context_updates=updates)

    def _coverage_faq(self) -> DialogueAct:
        practice_names = self._practice_names_for_coverage_faq()
        insurer_mention = self._insurer_mention_for_coverage_faq()
        query = insurer_mention or (self.form.text or "")

        if practice_names and self._has_insurer_for_practice_faq(insurer_mention, query):
            return self._practice_scoped_coverage_faq(
                practice_names, insurer_mention or query, query
            )

        return self._insurer_only_coverage_faq(insurer_mention, query)

    def _practice_names_for_coverage_faq(self) -> list[str]:
        names: list[str] = []
        if self.form.proposal is not None:
            names.extend(self.form.proposal.entities.practices)
        names = claimed_practice_names(names)
        if not names:
            names = claimed_practice_names(self.request.practices_list())
        if not names:
            raw = self.form.facts.value_of("practices")
            if isinstance(raw, list):
                names = claimed_practice_names([str(n) for n in raw])
        return names

    def _insurer_only_coverage_faq(self, insurer_mention: str | None, query: str) -> DialogueAct:
        """Insurer-only coverage FAQ: accept yes/no, never conditions_text.

        Uses the coverage-row name (ADR 0040). Practice-scoped FAQ is a
        different path. Ambiguous matches are not guessed; an unmatched
        named insurer uses the existing insurer_unknown handoff.
        """
        if self.knowledge.coverage_unavailable:
            return Handoff(kind="generic", reason="coverage unavailable")

        match = match_insurer(list(self.knowledge.coverage), query)
        if match is not None and match.entry is not None:
            return AnswerFaq(kind="coverage", payload={"name": match.entry.name})
        if match is not None and match.candidates:
            return AnswerFaq(kind="coverage", payload={})

        mention = (insurer_mention or "").strip()
        if mention:
            return Handoff(
                kind="insurer_unknown",
                reason="insurer not found in coverage sheet",
                dossier={"mention": mention},
            )
        return AnswerFaq(kind="coverage", payload={})

    def _has_insurer_for_practice_faq(self, insurer_mention: str | None, query: str) -> bool:
        if insurer_mention:
            return True
        return resolve_insurer(list(self.knowledge.coverage), query) is not None

    def _insurer_mention_for_coverage_faq(self) -> str | None:
        if self.form.proposal is not None and self.form.proposal.entities.insurer_mention:
            return self.form.proposal.entities.insurer_mention
        fact = self.form.facts.get("insurer")
        if fact is not None:
            return str(fact.value)
        coverage_slot = self.request.slots.value_of("coverage")
        if coverage_slot:
            return str(coverage_slot)
        ctx = self.form.context.get("order_coverage") or {}
        if ctx.get("name"):
            return str(ctx.get("name"))
        return None

    def _practice_scoped_coverage_faq(
        self, practice_names: list[str], insurer_mention: str, query: str
    ) -> DialogueAct:
        entry = resolve_insurer(list(self.knowledge.coverage), insurer_mention)
        if entry is None:
            entry = resolve_insurer(list(self.knowledge.coverage), query)
        if entry is None:
            return Handoff(
                kind="generic",
                reason="practice coverage FAQ: insurer not resolved",
                dossier={"mention": insurer_mention, "practices": practice_names},
            )

        nomen = self.gates.tables.nomen if self.gates.tables is not None else []
        matches = match_practices(practice_names, nomen)
        if not matches.matched or matches.unmatched:
            return Handoff(
                kind="generic",
                reason="practice coverage FAQ: practice not matched in Nomen",
                dossier={
                    "insurer": entry.name,
                    "practices": practice_names,
                    "unmatched": list(matches.unmatched),
                },
            )

        primary = matches.matched[0]
        outcome = evaluate_practice_coverage(entry, primary)
        if outcome.verdict == PracticeCoverageVerdict.UNKNOWN:
            return Handoff(
                kind="generic",
                reason="practice coverage FAQ: conditions_text not interpretable",
                dossier={
                    "insurer": entry.name,
                    "practice": primary.as_written,
                },
            )

        return AnswerFaq(
            kind="coverage",
            payload={
                "scope": "practice",
                "name": entry.name,
                "practice": primary.as_written,
                "verdict": outcome.verdict.value,
                "excerpt": outcome.excerpt,
            },
        )

    def _prep_faq(self) -> AnswerFaq:
        note = self.knowledge.preparation
        return AnswerFaq(kind="prep", payload={"note": note} if note else {})

    def _interleave_faq(
        self, *, pending: str, reask: DialogueAct, target: ConversationState
    ) -> PolicyDecision | None:
        """A question asked in the middle of a slot. Answered from the
        interpreter's intent (no second model call to 'decide what to do').
        None means this was a failed attempt at the slot, same as before."""
        asked = int(self.form.context.get("deviation_count", 0))
        if asked >= MAX_DEVIATIONS:
            return None
        proposal = self.form.proposal
        if proposal is None:
            return None
        faq: DialogueAct | None = None
        if proposal.intent == TurnIntent.FAQ_HOURS:
            faq = self._hours_faq()
        elif proposal.intent == TurnIntent.FAQ_COVERAGE:
            decision = self._policy_for_coverage_faq(
                target, context_updates={"deviation_count": asked + 1}
            )
            if decision.derive:
                return decision
            faq = decision.acts[0]
        elif proposal.intent == TurnIntent.FAQ_PREP:
            faq = self._prep_faq()
        elif proposal.intent == TurnIntent.OUT_OF_SCOPE:
            faq = Refuse(kind="out_of_scope")
        else:
            return None
        return PolicyDecision(
            acts=(faq, reask),
            state_target=target,
            context_updates={"deviation_count": asked + 1},
        )

    # -- tenant helpers -------------------------------------------------------

    def _sedes(self) -> list[SedeConfig]:
        tenant = self.knowledge.tenant
        return list(tenant.sedes) if tenant else []

    def _sede(self, sede_id) -> SedeConfig | None:
        tenant = self.knowledge.tenant
        return tenant.get_sede(sede_id) if tenant and sede_id else None

    def _sedes_names(self) -> str:
        return ", ".join(s.name for s in self._sedes())

    def _remembered_sede(self, scratchpad: Scratchpad) -> tuple[SedeConfig, FactSource] | None:
        fact = scratchpad.get("sede")
        if fact is None:
            return None
        sede = self._sede(fact.value)
        return (sede, fact.source) if sede is not None else None
