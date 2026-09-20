"""The turn policy: proposal + paper → acts. No I/O, no model.

Phase 4 of the mostrador redesign. `decide()` is the only place that chooses
what happens this turn. Knowledge (coverage rows, gate tables, tenant sedes)
is passed in already fetched; this module never talks to Sheets, LabWin, or
Anthropic. The model may have *read* the turn (`TurnProposal`); it does not
pick the act.

Wizard state names stay (ELIGIENDO_SEDE, PIDIENDO_DATOS, …). Phase 5 is the
one that collapses them onto `requests.status`.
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
from app.domain.order import OrderExtraction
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
from app.services.coverage import InsurerMatch, match_candidate, match_insurer
from app.services.gates import GatesReport, GateTables, run_gates
from app.services.order_intent import detect_order_intent, detect_order_negation
from app.services.security import detect_injection
from app.services.validators import resolve_insurer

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

LLM_STATES = frozenset(
    {ConversationState.INICIO, ConversationState.CONSULTA_GENERAL, ConversationState.CONFIRMADA}
)


@dataclass(frozen=True)
class TurnForm:
    """What the desk knows this turn. Wizard-era stand-in for the request row
    (Phase 5). `message_type` is WhatsApp's, plus two synthetic values the
    outbox handlers use: `extraction_outcome`, `write_outcome`."""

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
    extraction: OrderExtraction | None = None
    insurer_match: InsurerMatch | None = None
    order_id: str | None = None
    write_ok: bool | None = None
    protocol_number: str | None = None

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
    """What `decide()` chose. `render()` turns `acts` into the reply body;
    inbound maps `effects` onto outbox items and applies the rest."""

    acts: tuple[DialogueAct, ...]
    state_target: ConversationState | None = None
    effects: tuple[str, ...] = ()
    derive: bool = False
    reason: str = ""
    context_updates: dict = field(default_factory=dict)
    order_validated_data: dict | None = None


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
        return _Decide(form, knowledge, gates).run()
    except Exception as exc:  # noqa: BLE001 — fail closed
        return _handoff("generic", f"decide failed: {exc}")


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

    def run(self) -> PolicyDecision:
        kind = self.form.message_type
        if kind == "extraction_outcome":
            return self._extraction_outcome()
        if kind == "write_outcome":
            return self._write_outcome()
        if kind == "image":
            return self._image()
        if kind != "text" or not self.form.text:
            return PolicyDecision(acts=(Refuse(kind="unsupported"),))
        injected = detect_injection(self.form.text)
        if injected:
            return PolicyDecision(acts=(Refuse(kind="injection"),))
        state = self.form.state
        if state == ConversationState.VERIFICANDO_COBERTURA:
            return self._verifying_text()
        if state == ConversationState.PIDIENDO_DATOS:
            return self._datos_text()
        if state == ConversationState.ELIGIENDO_SEDE:
            return self._sede_text()
        if state == ConversationState.CONFIRMANDO_ALTA:
            return self._confirmation_text()
        if state == ConversationState.CORRIGIENDO_DATOS:
            return self._correccion_text()
        if state == ConversationState.EXTRAYENDO:
            return PolicyDecision(acts=(Waiting(kind="extracting"),))
        if state == ConversationState.CARGANDO_LABWIN:
            return PolicyDecision(acts=(Waiting(kind="writing"),))
        return self._general_text()

    # -- image / outbox -------------------------------------------------------

    def _image(self) -> PolicyDecision:
        if self.form.media_id and self.knowledge.extraction_wired:
            return PolicyDecision(
                acts=(AckPhoto(),),
                state_target=ConversationState.EXTRAYENDO,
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
        sede = self._sede(ctx.get("order_sede_id"))
        coverage = ctx.get("order_coverage") or {}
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
            state_target=ConversationState.CONFIRMADA,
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
                    state_target=ConversationState.CONSULTA_GENERAL,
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
        if not insurer:
            settled = self._coverage_from_scratchpad(scratchpad, extraction, dni)
            if settled is not None:
                return settled
            return PolicyDecision(
                acts=(AskSlot(slot="insurer", mode="open"),),
                state_target=ConversationState.VERIFICANDO_COBERTURA,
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
                state_target=ConversationState.VERIFICANDO_COBERTURA,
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
            return _handoff(
                "particular",
                "patient is particular (stated in chat)",
                context_updates={
                    "pending_question": None,
                    "order_document_number": dni,
                    "order_photo_attempts": 0,
                },
            )
        if entry is not None:
            return PolicyDecision(
                acts=(AskSlot(slot="insurer", mode="confirm_inferred", inferred_label=entry.name),),
                state_target=ConversationState.VERIFICANDO_COBERTURA,
                context_updates={
                    "pending_question": "obra_social",
                    "order_document_number": dni,
                    "order_photo_attempts": 0,
                    PENDING_CONFIRM_KEY: {"field": "insurer", "value": entry.name},
                },
            )
        return None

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
        merged_form = replace(self.form, context={**self.form.context, **persistence})
        decision = _Decide(merged_form, self.knowledge, self.gates)._advance_flow(
            extraction=extraction
        )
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

    # -- wizard text answers --------------------------------------------------

    def _verifying_text(self) -> PolicyDecision:
        text = self.form.text or ""
        context = self.form.context
        extraction = self.form.extraction
        pending = pending_confirm(context, "insurer")
        if pending is not None:
            answer = normalize(text)
            if answer in _CONFIRM_YES:
                entry = resolve_insurer(list(self.knowledge.coverage), str(pending))
                if entry is not None:
                    if extraction is None:
                        return _handoff(
                            "generic",
                            "no stored extraction to run gates",
                            context_updates={
                                "pending_question": None,
                                "pending_insurer_candidates": [],
                            },
                        )
                    cleared = replace(self.form, context={**context, PENDING_CONFIRM_KEY: None})
                    return _Decide(cleared, self.knowledge, self.gates)._settle_coverage(
                        entry, dni_in_play(cleared.context, cleared.facts), extraction
                    )
            if answer in _CONFIRM_NO:
                scratchpad = load_scratchpad(context)
                scratchpad.forget("insurer")
                return PolicyDecision(
                    acts=(AskSlot(slot="insurer", mode="open"),),
                    state_target=ConversationState.VERIFICANDO_COBERTURA,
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
                if extraction is None:
                    return _handoff("generic", "no stored extraction to run gates")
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
                target=ConversationState.VERIFICANDO_COBERTURA,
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
                    state_target=ConversationState.VERIFICANDO_COBERTURA,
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
            return _handoff(
                "particular",
                "patient is particular",
                context_updates={"pending_question": None},
            )
        if self.knowledge.coverage_unavailable:
            return _handoff("generic", "coverage unavailable")
        match = match_insurer(list(self.knowledge.coverage), text)
        if match is not None and match.entry is not None:
            if extraction is None:
                return _handoff("generic", "no stored extraction to run gates")
            return self._settle_coverage(
                match.entry, dni_in_play(context, self.form.facts), extraction
            )
        if match is not None and match.candidates:
            names = tuple(e.name for e in match.candidates)
            return PolicyDecision(
                acts=(AskSlot(slot="insurer", candidates=names, insurer_as_written=text),),
                state_target=ConversationState.VERIFICANDO_COBERTURA,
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
                    state_target=ConversationState.PIDIENDO_DATOS,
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
                target=ConversationState.PIDIENDO_DATOS,
            )
            if asked is not None:
                return asked
            attempts = int(context.get("dni_attempts", 0)) + 1
            if attempts < MAX_ATTEMPTS["dni"]:
                return PolicyDecision(
                    acts=(AskSlot(slot="dni", mode="open", invalid=True),),
                    state_target=ConversationState.PIDIENDO_DATOS,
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
        decision = _Decide(merged, self.knowledge, self.gates)._after_dni(sede_id, dni)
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
                    state_target=ConversationState.ELIGIENDO_SEDE,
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
                target=ConversationState.ELIGIENDO_SEDE,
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
                    state_target=ConversationState.ELIGIENDO_SEDE,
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
        decision = _Decide(merged, self.knowledge, self.gates)._advance_flow()
        return replace(decision, context_updates={**chosen, **decision.context_updates})

    def _confirmation_text(self) -> PolicyDecision:
        text = self.form.text or ""
        context = self.form.context
        extraction = self.form.extraction
        q = normalize(text)
        if q in _CONFIRM_YES:
            order_id = self.form.order_id
            sede_id = context.get("order_sede_id")
            if order_id is None or sede_id is None:
                return _handoff(
                    "generic",
                    "no stored order to write",
                    context_updates={"pending_question": None},
                )
            return PolicyDecision(
                acts=(Waiting(kind="writing"),),
                state_target=ConversationState.CARGANDO_LABWIN,
                effects=("enqueue_write",),
                context_updates={"pending_question": None},
            )
        if q in _CONFIRM_NO:
            return PolicyDecision(
                acts=(AskSlot(slot="correction", mode="open"),),
                state_target=ConversationState.CORRIGIENDO_DATOS,
                context_updates={"confirm_attempts": 0, "correct_attempts": 0},
            )
        moved = self.form.stated_now("sede")
        if moved is not None and moved != context.get("order_sede_id"):
            sede = self._sede(moved)
            if sede is not None:
                confirm = self._confirm_list(extraction, sede_name=sede.name)
                confirm = replace(confirm, note=f"Listo, te anoto en {sede.name}.")
                return PolicyDecision(
                    acts=(confirm,),
                    state_target=ConversationState.CONFIRMANDO_ALTA,
                    context_updates={
                        "order_sede_id": sede.id,
                        "confirm_attempts": 0,
                        PENDING_CONFIRM_KEY: None,
                    },
                )
        asked = self._interleave_faq(
            pending="¿Confirmo el alta?",
            reask=self._confirm_list(extraction),
            target=ConversationState.CONFIRMANDO_ALTA,
        )
        if asked is not None:
            return asked
        attempts = int(context.get("confirm_attempts", 0)) + 1
        if attempts < MAX_ATTEMPTS["confirmar"]:
            return PolicyDecision(
                acts=(self._confirm_list(extraction, unclear=True),),
                state_target=ConversationState.CONFIRMANDO_ALTA,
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
                target=ConversationState.CORRIGIENDO_DATOS,
            )
            if asked is not None:
                return asked
            attempts = int(context.get("correct_attempts", 0)) + 1
            if attempts < MAX_ATTEMPTS["corregir"]:
                return PolicyDecision(
                    acts=(AskSlot(slot="correction", mode="open", invalid=True),),
                    state_target=ConversationState.CORRIGIENDO_DATOS,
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
        decision = _Decide(merged, self.knowledge, self.gates)._advance_flow()
        return replace(decision, context_updates={**dropped, **decision.context_updates})

    # -- chain: sede → dni → confirm ------------------------------------------

    def _advance_flow(self, extraction: OrderExtraction | None = None) -> PolicyDecision:
        context = self.form.context
        scratchpad = self.form.facts
        filled: dict = {}
        sede_id = context.get("order_sede_id")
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
                        state_target=ConversationState.ELIGIENDO_SEDE,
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
                state_target=ConversationState.ELIGIENDO_SEDE,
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
                    state_target=ConversationState.PIDIENDO_DATOS,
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
                state_target=ConversationState.PIDIENDO_DATOS,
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
            return PolicyDecision(
                acts=(
                    self._confirm_list(extraction, sede_name=sede.name if sede else None, dni=dni),
                ),
                state_target=ConversationState.CONFIRMANDO_ALTA,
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
            state_target=ConversationState.CONSULTA_GENERAL,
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
        unread = 0
        if extraction is not None:
            unread = int(extraction.unread_practice_count or 0)
        if sede_name is None:
            sede = self._sede(self.form.context.get("order_sede_id"))
            sede_name = sede.name if sede else None
        if dni is None:
            dni = dni_in_play(self.form.context, self.form.facts)
        return ConfirmList(
            practices=names,
            sede=sede_name,
            dni_last4=dni_last4(dni),
            unread_count=unread,
            unclear=unclear,
        )

    # -- general chat ---------------------------------------------------------

    def _general_text(self) -> PolicyDecision:
        text = self.form.text or ""
        state = self.form.state
        proposal = self.form.proposal
        no_order_hint = proposal is not None and proposal.entities.has_order is False
        if state in (
            ConversationState.INICIO,
            ConversationState.CONSULTA_GENERAL,
            ConversationState.ESPERANDO_ORDEN,
        ) and detect_order_negation(text):
            return _handoff("sin_orden", "estudio_sin_orden")
        if state in (ConversationState.INICIO, ConversationState.CONSULTA_GENERAL):
            if detect_order_intent(text) and not no_order_hint:
                return PolicyDecision(
                    acts=(InvitePhoto(),),
                    state_target=ConversationState.ESPERANDO_ORDEN,
                )
        if state not in LLM_STATES and state != ConversationState.ESPERANDO_ORDEN:
            return _handoff("generic", f"unexpected state {state}")
        if self.knowledge.tenant is None:
            return _handoff("generic", "llm or tenant config not available")
        return self._answer_in_general(no_order_hint=no_order_hint)

    def _answer_in_general(self, *, no_order_hint: bool) -> PolicyDecision:
        proposal = self.form.proposal
        intent = proposal.intent if proposal is not None else None
        if intent == TurnIntent.HUMAN:
            return _handoff("generic", "llm intent pedir_humano")
        if intent == TurnIntent.OUT_OF_SCOPE:
            return PolicyDecision(
                acts=(Refuse(kind="out_of_scope"),),
                state_target=ConversationState.CONSULTA_GENERAL,
            )
        if intent == TurnIntent.FAQ_HOURS:
            return PolicyDecision(
                acts=(self._hours_faq(),),
                state_target=ConversationState.CONSULTA_GENERAL,
            )
        if intent == TurnIntent.FAQ_COVERAGE:
            return PolicyDecision(
                acts=(self._coverage_faq(),),
                state_target=ConversationState.CONSULTA_GENERAL,
            )
        if intent == TurnIntent.FAQ_PREP:
            return PolicyDecision(
                acts=(self._prep_faq(),),
                state_target=ConversationState.CONSULTA_GENERAL,
            )
        # No proposal, or OTHER / FILL_SLOT / CONFIRM in a chat state: small talk.
        # The phrase-list invite already ran; remaining text is Haiku's to phrase.
        return PolicyDecision(
            acts=(
                AnswerFaq(
                    kind="general",
                    payload={
                        "patient_text": self.form.text,
                        "no_order_hint": no_order_hint,
                    },
                ),
            ),
            state_target=ConversationState.CONSULTA_GENERAL,
        )

    def _hours_faq(self) -> AnswerFaq:
        mention = None
        if self.form.proposal is not None:
            mention = self.form.proposal.entities.sede_mention
        sede = match_sede(mention or self.form.text or "", self._sedes())
        if sede is not None:
            return AnswerFaq(
                kind="hours",
                payload={"sede_name": sede.name, "hours": sede.opening_hours or ""},
            )
        rows = [{"sede_name": s.name, "hours": s.opening_hours or ""} for s in self._sedes()]
        return AnswerFaq(kind="hours", payload={"sedes": rows})

    def _coverage_faq(self) -> AnswerFaq:
        mention = None
        if self.form.proposal is not None:
            mention = self.form.proposal.entities.insurer_mention
        query = mention or (self.form.text or "")
        entry = resolve_insurer(list(self.knowledge.coverage), query)
        if entry is None:
            ctx = self.form.context.get("order_coverage") or {}
            if ctx.get("name"):
                return AnswerFaq(
                    kind="coverage",
                    payload={
                        "name": ctx.get("name"),
                        "conditions_text": ctx.get("conditions_text") or "",
                    },
                )
            return AnswerFaq(kind="coverage", payload={})
        return AnswerFaq(
            kind="coverage",
            payload={"name": entry.name, "conditions_text": entry.conditions_text or ""},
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
            faq = self._coverage_faq()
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
