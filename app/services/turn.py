"""`decide()`: the turn's policy. Pure.

Phase 4 of the mostrador redesign. Given a structured read of the message
(`TurnProposal`), the paper (`context` / scratchpad), and whatever knowledge
lookups the caller already made, this returns the acts the desk will perform,
the wizard state to move to, and the effects to apply. It never talks to a
model, never opens a session, never enqueues: those stay with inbound.py,
which is the only thing that calls LabWin.

The model never chooses the act. `TurnProposal.proposed_action` is logged
elsewhere and ignored here. Intent and entities are *data* — code decides
what they are worth.

Wizard state names are unchanged this phase (Phase 5 collapses them).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from uuid import UUID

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
    masked_fields,
)
from app.domain.tenant import Sede as SedeConfig
from app.domain.tenant import Tenant as TenantConfig
from app.domain.turn import TurnIntent, TurnProposal
from app.providers.knowledge import CoverageEntry, normalize
from app.repositories.outbox import OUTBOX_TYPE_LABWIN_CREATE, OUTBOX_TYPE_ORDER_EXTRACT
from app.services.coverage import InsurerMatch, match_candidate, match_insurer
from app.services.gates import GatesReport
from app.services.order_intent import detect_order_intent, detect_order_negation
from app.services.render import ORDER_SEDE_CHANGED

# How many tries a patient gets at each question before the conversation goes
# to a person. Per step rather than one constant so a step can be tuned
# without touching the branches.
MAX_ATTEMPTS: dict[str, int] = {
    "foto": 2,
    "obra_social": 3,
    "sede": 3,
    "dni": 3,
    "confirmar": 3,
    "corregir": 3,
}
MAX_DEVIATIONS = 3

# The yes/no the flow is waiting on for a fact it inferred rather than was
# told. Same key inbound.py already persisted (ADR 0032).
PENDING_CONFIRM_KEY = "pending_confirm"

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

_DIGIT_RUN_RE = re.compile(r"\d+(?:[. ]\d{3})+|\d+")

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

_HAIKU_STATES = frozenset(
    {
        ConversationState.INICIO,
        ConversationState.CONSULTA_GENERAL,
        ConversationState.CONFIRMADA,
        ConversationState.ESPERANDO_ORDEN,
    }
)
_SLOT_STATES = frozenset(
    {
        ConversationState.VERIFICANDO_COBERTURA,
        ConversationState.PIDIENDO_DATOS,
        ConversationState.ELIGIENDO_SEDE,
        ConversationState.CONFIRMANDO_ALTA,
        ConversationState.CORRIGIENDO_DATOS,
    }
)


class TurnKind(StrEnum):
    TEXT = "text"
    IMAGE = "image"
    EXTRACTION = "extraction_outcome"
    LABWIN = "labwin_outcome"


@dataclass
class DeviationVerdict:
    """What the mid-step classifier said, already fetched by the caller."""

    kind: str
    reply_text: str = ""


@dataclass
class TurnInput:
    """One inbound event, already interpreted and merged onto the paper."""

    kind: TurnKind
    state: ConversationState
    context: dict
    tenant_slug: str
    conversation_id: str = ""
    text: str | None = None
    media_id: str | None = None
    proposal: TurnProposal | None = None
    stated_sede_now: Any = None
    injection_category: str | None = None
    labwin_status: str | None = None  # success | dry_run | failed | missing
    labwin_numero: str | None = None
    # Set when the extraction pipeline itself failed (download/vision), as
    # opposed to a successful vision call that still could not read the photo.
    failure_reason: str | None = None


@dataclass
class TurnKnowledge:
    """Lookups the caller already made. `decide()` does not fetch."""

    tenant: TenantConfig | None = None
    extraction_wired: bool = False
    write_wired: bool = False
    gates_report_only: bool = False
    llm_wired: bool = False
    coverage_entries: list[CoverageEntry] | None = None
    coverage_unavailable: bool = False
    extraction: OrderExtraction | None = None
    order_id: UUID | None = None
    insurer_match: InsurerMatch | None = None
    settled_entry: CoverageEntry | None = None
    gates_report: GatesReport | None = None
    gates_unavailable: bool = False
    patient_status: str = "unavailable"
    preparation: str | None = None
    deviation: DeviationVerdict | None = None


@dataclass(frozen=True)
class Effect:
    """A side effect inbound will apply. `decide()` only names it."""

    type: str  # context | enqueue_extract | enqueue_write | validated_data
    payload: dict = field(default_factory=dict)


@dataclass
class TurnDecision:
    """Policy output: acts to render, wizard target, effects to apply."""

    acts: list[DialogueAct]
    state_target: ConversationState | None = None
    effects: list[Effect] = field(default_factory=list)
    derive: bool = False
    reason: str = ""


def extract_dni(text: str) -> str | None:
    """A 6–9 digit document number out of free text (Argentine DNI is 7–8; 6
    covers the oldest patients, 9 is slack). Contiguous runs only."""
    candidates = set()
    for run in _DIGIT_RUN_RE.findall(text or ""):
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


def is_yes(text: str) -> bool:
    return normalize(text) in _CONFIRM_YES


def is_no(text: str) -> bool:
    return normalize(text) in _CONFIRM_NO


def pending_confirm(context: dict, field: str):
    pending = context.get(PENDING_CONFIRM_KEY) or {}
    if not isinstance(pending, dict) or pending.get("field") != field:
        return None
    return pending.get("value")


def dni_in_play(context: dict, scratchpad: Scratchpad | None = None) -> str | None:
    pad = scratchpad if scratchpad is not None else load_scratchpad(context)
    return pad.value_of("dni", FactSource.STATED) or context.get("order_document_number")


def dni_last4(dni: str | None) -> str:
    digits = "".join(c for c in (dni or "") if c.isdigit())
    return digits[-4:] if len(digits) >= 4 else digits


def should_classify_deviation(inp: TurnInput, kn: TurnKnowledge) -> bool:
    """Whether the caller should spend a mid-step classifier call.

    Mirrors today's `_answer_deviation` call sites: only when the slot parser
    already failed, and never in general chat.
    """
    if inp.kind is not TurnKind.TEXT or not inp.text:
        return False
    if inp.state not in _SLOT_STATES:
        return False
    asked = int(inp.context.get("deviation_count", 0))
    if asked >= MAX_DEVIATIONS:
        return False
    text = inp.text
    if inp.state == ConversationState.PIDIENDO_DATOS:
        if pending_confirm(inp.context, "dni") is not None and (is_yes(text) or is_no(text)):
            return False
        return extract_dni(text) is None
    if inp.state == ConversationState.ELIGIENDO_SEDE:
        if pending_confirm(inp.context, "sede") is not None and (is_yes(text) or is_no(text)):
            return False
        sedes = list(kn.tenant.sedes) if kn.tenant else []
        return match_sede(text, sedes) is None
    if inp.state == ConversationState.CONFIRMANDO_ALTA:
        if is_yes(text) or is_no(text):
            return False
        return inp.stated_sede_now is None
    if inp.state == ConversationState.CORRIGIENDO_DATOS:
        return match_correction(text) is None
    if inp.state == ConversationState.VERIFICANDO_COBERTURA:
        candidates = inp.context.get("pending_insurer_candidates") or []
        if not candidates:
            return False
        if pending_confirm(inp.context, "insurer") is not None and (is_yes(text) or is_no(text)):
            return False
        entries = _candidate_entries(kn, candidates)
        return match_candidate(entries, text) is None
    return False


def resolved_coverage_entry(inp: TurnInput, kn: TurnKnowledge) -> CoverageEntry | None:
    """The coverage-sheet row this turn settles, or None if it does not.

    Used by the caller to know whether to run the pre-write gates (I/O) before
    calling `decide()`. Particular is not a settlement — it is a handoff on
    the photo path today, and Phase 5 is what turns it into a write.
    """
    if kn.coverage_unavailable:
        return None
    if inp.kind is TurnKind.EXTRACTION:
        if kn.extraction is None or _needs_retake(kn.extraction):
            return None
        match = kn.insurer_match
        if match is not None and match.entry is not None:
            return match.entry
        pad = load_scratchpad(inp.context)
        fact = pad.get("insurer")
        if fact is not None and fact.source is not FactSource.INFERRED:
            return _entry_by_name(kn, fact.value)
        return None
    if inp.kind is TurnKind.TEXT and inp.state == ConversationState.VERIFICANDO_COBERTURA:
        text = inp.text or ""
        pending = pending_confirm(inp.context, "insurer")
        if pending is not None and is_yes(text):
            return _entry_by_name(kn, pending)
        candidates = inp.context.get("pending_insurer_candidates") or []
        if candidates:
            pick = match_candidate(_candidate_entries(kn, candidates), text)
            return pick
        if is_particular_reply(text):
            return None
        match = match_insurer(kn.coverage_entries or [], text) if kn.coverage_entries else None
        if match is not None and match.entry is not None:
            return match.entry
    return None


def decide(inp: TurnInput, kn: TurnKnowledge) -> TurnDecision:
    """Pure policy. Knowledge lookups are passed in; the model never chooses."""
    if inp.kind is TurnKind.IMAGE:
        return _decide_image(inp, kn)
    if inp.kind is TurnKind.EXTRACTION:
        return _decide_extraction(inp, kn)
    if inp.kind is TurnKind.LABWIN:
        return _decide_labwin(inp, kn)
    return _decide_text(inp, kn)


def _decide_image(inp: TurnInput, kn: TurnKnowledge) -> TurnDecision:
    if inp.media_id and kn.extraction_wired:
        return _ok(
            [AckPhoto()],
            ConversationState.EXTRAYENDO,
            {
                "pending_insurer_candidates": [],
                "pending_question": None,
                PENDING_CONFIRM_KEY: None,
            },
            effects=[
                Effect(
                    "enqueue_extract",
                    {
                        "tenant_slug": inp.tenant_slug,
                        "conversation_id": inp.conversation_id,
                        "wa_message_id": "",  # inbound fills the real id
                        "media_id": inp.media_id,
                    },
                )
            ],
        )
    return _ok([Refuse(kind="image_unprocessed")])


def _decide_labwin(inp: TurnInput, kn: TurnKnowledge) -> TurnDecision:
    if inp.labwin_status in ("failed", "missing"):
        return _hand(
            inp.failure_reason or "labwin create order failed",
            template="write_failed",
        )
    sede = _sede(kn, (inp.context or {}).get("order_sede_id"))
    coverage = inp.context.get("order_coverage") or {}
    return _ok(
        [
            Closing(
                sede_name=sede.name if sede else "(sede pendiente)",
                protocol=inp.labwin_numero if inp.labwin_status == "success" else None,
                coverage_name=coverage.get("name"),
                conditions_text=coverage.get("conditions_text"),
                requires_authorization=bool(coverage.get("requires_authorization")),
                order_validity_days=coverage.get("order_validity_days"),
                preparation=inp.context.get("order_preparation") or kn.preparation,
                opening_hours=(sede.opening_hours if sede else None) or None,
            )
        ],
        ConversationState.CONFIRMADA,
    )


def _decide_extraction(inp: TurnInput, kn: TurnKnowledge) -> TurnDecision:
    if inp.failure_reason:
        return _hand(inp.failure_reason, template="pipeline_failure")
    extraction = kn.extraction
    if extraction is None or _needs_retake(extraction):
        attempts = int(inp.context.get("order_photo_attempts", 0)) + 1
        if attempts < MAX_ATTEMPTS["foto"]:
            return _ok(
                [AskSlot(slot="photo")],
                ConversationState.CONSULTA_GENERAL,
                {"order_photo_attempts": attempts},
            )
        return _hand(
            "order photo unreadable after 2 attempts",
            template="unreadable",
            ctx={"order_photo_attempts": 0},
        )

    pad = load_scratchpad(inp.context)
    dni = dni_in_play(inp.context, pad)
    insurer = (extraction.insurer_name or "").strip()
    if not insurer:
        from_pad = _coverage_from_scratchpad(inp, kn, pad, dni)
        if from_pad is not None:
            return from_pad
        return _ok(
            [AskSlot(slot="coverage", mode="open")],
            ConversationState.VERIFICANDO_COBERTURA,
            {
                "pending_question": "obra_social",
                "order_document_number": dni,
                "order_photo_attempts": 0,
            },
        )
    match = kn.insurer_match
    if match is not None and match.entry is not None:
        return _settle_coverage(inp, kn, match.entry, dni)
    if match is not None and match.candidates:
        names = [e.name for e in match.candidates]
        return _ok(
            [AskSlot(slot="coverage", mode="open", candidates=names, insurer_as_written=insurer)],
            ConversationState.VERIFICANDO_COBERTURA,
            {
                "pending_insurer_candidates": names,
                "order_document_number": dni,
                "order_photo_attempts": 0,
                "candidate_attempts": 0,
            },
        )
    return _hand(
        "insurer not found in coverage sheet",
        template="insurer_unknown_order",
        mention=insurer,
        ctx={"order_photo_attempts": 0},
        context=inp.context,
    )


def _coverage_from_scratchpad(
    inp: TurnInput, kn: TurnKnowledge, pad: Scratchpad, dni: str | None
) -> TurnDecision | None:
    fact = pad.get("insurer")
    entry = _entry_by_name(kn, fact.value) if fact is not None else None
    if entry is not None and fact is not None and fact.source is not FactSource.INFERRED:
        return _settle_coverage(inp, kn, entry, dni)
    if pad.value_of("particular", FactSource.STATED) is True:
        # Photo path, stated particular: same as answering the question. Not a
        # new "particular → derive" rule for sin-orden (that write is Phase 5).
        return _hand(
            "patient is particular (stated in chat)",
            template="particular",
            ctx={
                "pending_question": None,
                "order_document_number": dni,
                "order_photo_attempts": 0,
            },
            context=inp.context,
        )
    if entry is not None:
        return _ok(
            [AskSlot(slot="coverage", mode="confirm_inferred", inferred_label=entry.name)],
            ConversationState.VERIFICANDO_COBERTURA,
            {
                "pending_question": "obra_social",
                "order_document_number": dni,
                "order_photo_attempts": 0,
                PENDING_CONFIRM_KEY: {"field": "insurer", "value": entry.name},
            },
        )
    return None


def _decide_text(inp: TurnInput, kn: TurnKnowledge) -> TurnDecision:
    if inp.injection_category:
        return _ok([Refuse(kind="injection")])
    if inp.state == ConversationState.EXTRAYENDO:
        return _ok([Waiting(kind="extracting")])
    if inp.state == ConversationState.CARGANDO_LABWIN:
        return _ok([Waiting(kind="writing")])
    if not inp.text:
        return _ok([Refuse(kind="unsupported")])
    if inp.state == ConversationState.VERIFICANDO_COBERTURA:
        return _decide_coverage_text(inp, kn)
    if inp.state == ConversationState.PIDIENDO_DATOS:
        return _decide_dni_text(inp, kn)
    if inp.state == ConversationState.ELIGIENDO_SEDE:
        return _decide_sede_text(inp, kn)
    if inp.state == ConversationState.CONFIRMANDO_ALTA:
        return _decide_confirm_text(inp, kn)
    if inp.state == ConversationState.CORRIGIENDO_DATOS:
        return _decide_correction_text(inp, kn)
    if inp.state in _HAIKU_STATES:
        return _decide_general_chat(inp, kn)
    return _hand(f"unexpected state {inp.state}", context=inp.context)


def _decide_general_chat(inp: TurnInput, kn: TurnKnowledge) -> TurnDecision:
    text = inp.text or ""
    no_order_hint = inp.proposal is not None and inp.proposal.entities.has_order is False
    if inp.state in (
        ConversationState.INICIO,
        ConversationState.CONSULTA_GENERAL,
        ConversationState.ESPERANDO_ORDEN,
    ) and detect_order_negation(text):
        return _hand("estudio_sin_orden", template="sin_orden", context=inp.context)
    if inp.state in (ConversationState.INICIO, ConversationState.CONSULTA_GENERAL):
        if detect_order_intent(text) and not no_order_hint:
            return _ok([InvitePhoto()], ConversationState.ESPERANDO_ORDEN)
    if kn.tenant is None:
        return _hand("llm or tenant config not available", context=inp.context)
    # Interpret failure on a general-chat turn: fail closed (plan §3, Phase 4+).
    # `--llm off` still returns a neutral proposal, so replay is unaffected.
    if inp.proposal is None and not kn.llm_wired:
        return _hand("llm or tenant config not available", context=inp.context)
    if inp.proposal is None:
        return _hand("interpret_failed", context=inp.context)

    intent = inp.proposal.intent
    if intent is TurnIntent.HUMAN:
        return _hand("llm intent pedir_humano", context=inp.context)
    if intent is TurnIntent.OUT_OF_SCOPE:
        return _ok(
            [Refuse(kind="out_of_scope")],
            ConversationState.CONSULTA_GENERAL,
        )
    if intent is TurnIntent.FAQ_HOURS:
        return _ok(
            [AnswerFaq(kind="hours", payload=_hours_payload(inp, kn))],
            ConversationState.CONSULTA_GENERAL,
        )
    if intent is TurnIntent.FAQ_COVERAGE:
        return _ok(
            [AnswerFaq(kind="coverage", payload=_coverage_payload(inp, kn))],
            ConversationState.CONSULTA_GENERAL,
        )
    if intent is TurnIntent.FAQ_PREP:
        payload: dict[str, Any] = {}
        if kn.preparation:
            payload["preparation"] = kn.preparation
        return _ok(
            [AnswerFaq(kind="prep", payload=payload)],
            ConversationState.CONSULTA_GENERAL,
        )
    return _ok(
        [AnswerFaq(kind="small_talk", payload={"no_order_hint": no_order_hint})],
        ConversationState.CONSULTA_GENERAL,
    )


def _decide_coverage_text(inp: TurnInput, kn: TurnKnowledge) -> TurnDecision:
    text = inp.text or ""
    pending = pending_confirm(inp.context, "insurer")
    if pending is not None:
        if is_yes(text):
            entry = kn.settled_entry or _entry_by_name(kn, pending)
            if entry is not None:
                dni = dni_in_play(inp.context)
                return _settle_coverage(inp, kn, entry, dni, extra={PENDING_CONFIRM_KEY: None})
        if is_no(text):
            pad = load_scratchpad(inp.context)
            pad.forget("insurer")
            return _ok(
                [AskSlot(slot="coverage", mode="open")],
                ConversationState.VERIFICANDO_COBERTURA,
                {
                    "pending_question": "obra_social",
                    PENDING_CONFIRM_KEY: None,
                    SCRATCHPAD_KEY: pad.as_context(),
                },
            )

    candidates = inp.context.get("pending_insurer_candidates") or []
    if candidates:
        if kn.coverage_unavailable:
            return _hand("coverage unavailable during disambiguation", context=inp.context)
        entries = _candidate_entries(kn, candidates)
        entry = match_candidate(entries, text)
        if entry is not None:
            return _settle_coverage(inp, kn, entry, dni_in_play(inp.context))
        asked = _with_deviation(
            inp,
            kn,
            [AskSlot(slot="coverage", mode="open", candidates=candidates, insurer_as_written=text)],
            ConversationState.VERIFICANDO_COBERTURA,
            {},
        )
        if asked is not None:
            return asked
        attempts = int(inp.context.get("candidate_attempts", 0)) + 1
        if attempts < MAX_ATTEMPTS["obra_social"]:
            return _ok(
                [
                    AskSlot(
                        slot="coverage",
                        mode="open",
                        candidates=[e.name for e in entries],
                        insurer_as_written=text,
                    )
                ],
                ConversationState.VERIFICANDO_COBERTURA,
                {"candidate_attempts": attempts},
            )
        return _hand(
            "candidate not resolved after 3 attempts",
            template="candidate_unresolved",
            ctx={
                "pending_insurer_candidates": [],
                "pending_question": None,
                "candidate_attempts": 0,
            },
            context=inp.context,
        )

    if is_particular_reply(text):
        return _hand(
            "patient is particular",
            template="particular",
            ctx={"pending_question": None},
            context=inp.context,
        )
    if kn.coverage_unavailable:
        return _hand("coverage unavailable", context=inp.context)
    match = (
        match_insurer(kn.coverage_entries or [], text) if kn.coverage_entries is not None else None
    )
    if match is not None and match.entry is not None:
        return _settle_coverage(inp, kn, match.entry, dni_in_play(inp.context))
    if match is not None and match.candidates:
        names = [e.name for e in match.candidates]
        return _ok(
            [AskSlot(slot="coverage", mode="open", candidates=names, insurer_as_written=text)],
            ConversationState.VERIFICANDO_COBERTURA,
            {"pending_insurer_candidates": names, "candidate_attempts": 0},
        )
    return _hand(
        "insurer not found in coverage sheet",
        template="insurer_unknown_chat",
        mention=text,
        ctx={"pending_question": None},
        context=inp.context,
    )


def _decide_dni_text(inp: TurnInput, kn: TurnKnowledge) -> TurnDecision:
    text = inp.text or ""
    sede_id = inp.context.get("order_sede_id")
    pending = pending_confirm(inp.context, "dni")
    if pending is not None:
        if is_yes(text):
            return _accept_dni(inp, kn, sede_id, str(pending))
        if is_no(text):
            pad = load_scratchpad(inp.context)
            pad.forget("dni")
            return _ok(
                [AskSlot(slot="dni", mode="open")],
                ConversationState.PIDIENDO_DATOS,
                {
                    "pending_question": "dni",
                    PENDING_CONFIRM_KEY: None,
                    SCRATCHPAD_KEY: pad.as_context(),
                },
            )
    dni = extract_dni(text)
    if dni is None:
        asked = _with_deviation(
            inp, kn, [AskSlot(slot="dni", mode="open")], ConversationState.PIDIENDO_DATOS, {}
        )
        if asked is not None:
            return asked
        attempts = int(inp.context.get("dni_attempts", 0)) + 1
        if attempts < MAX_ATTEMPTS["dni"]:
            return _ok(
                [AskSlot(slot="dni", mode="open", retry=True)],
                ConversationState.PIDIENDO_DATOS,
                {"dni_attempts": attempts},
            )
        return _hand(
            "dni not resolved after 2 attempts",
            template="dni_give_up",
            ctx={"dni_attempts": 0, "pending_question": None},
            context=inp.context,
        )
    return _accept_dni(inp, kn, sede_id, dni)


def _accept_dni(inp: TurnInput, kn: TurnKnowledge, sede_id, dni: str) -> TurnDecision:
    pad = load_scratchpad(inp.context)
    pad.record("dni", dni, FactSource.STATED, correction=True)
    given = {
        "order_document_number": dni,
        "dni_attempts": 0,
        PENDING_CONFIRM_KEY: None,
        SCRATCHPAD_KEY: pad.as_context(),
    }
    decision = _after_dni(inp, kn, {**inp.context, **given}, sede_id, dni, given)
    return decision


def _decide_sede_text(inp: TurnInput, kn: TurnKnowledge) -> TurnDecision:
    text = inp.text or ""
    pending = pending_confirm(inp.context, "sede")
    sedes = list(kn.tenant.sedes) if kn.tenant else []
    names = _sedes_names(kn)
    if pending is not None:
        confirmed = _sede(kn, pending)
        if is_yes(text) and confirmed is not None:
            return _accept_sede(inp, kn, confirmed)
        if is_no(text):
            pad = load_scratchpad(inp.context)
            pad.forget("sede")
            return _ok(
                [AskSlot(slot="sede", mode="open", sede_names=names)],
                ConversationState.ELIGIENDO_SEDE,
                {
                    "pending_question": "sede",
                    PENDING_CONFIRM_KEY: None,
                    SCRATCHPAD_KEY: pad.as_context(),
                },
            )
    sede = match_sede(text, sedes)
    if sede is None:
        asked = _with_deviation(
            inp,
            kn,
            [AskSlot(slot="sede", mode="open", sede_names=names)],
            ConversationState.ELIGIENDO_SEDE,
            {},
        )
        if asked is not None:
            return asked
        attempts = int(inp.context.get("sede_attempts", 0)) + 1
        if attempts < MAX_ATTEMPTS["sede"]:
            return _ok(
                [AskSlot(slot="sede", mode="open", retry=True, sede_names=names)],
                ConversationState.ELIGIENDO_SEDE,
                {"sede_attempts": attempts},
            )
        return _hand(
            "sede not resolved after 2 attempts",
            template="sede_give_up",
            ctx={"sede_attempts": 0, "pending_question": None},
            context=inp.context,
        )
    return _accept_sede(inp, kn, sede)


def _accept_sede(inp: TurnInput, kn: TurnKnowledge, sede: SedeConfig) -> TurnDecision:
    pad = load_scratchpad(inp.context)
    pad.record("sede", sede.id, FactSource.STATED, correction=True)
    chosen = {
        "order_sede_id": sede.id,
        "sede_attempts": 0,
        PENDING_CONFIRM_KEY: None,
        SCRATCHPAD_KEY: pad.as_context(),
    }
    return _advance(inp, kn, {**inp.context, **chosen}, chosen)


def _decide_confirm_text(inp: TurnInput, kn: TurnKnowledge) -> TurnDecision:
    text = inp.text or ""
    if is_yes(text):
        order_id = kn.order_id
        sede_id = inp.context.get("order_sede_id")
        if order_id is None or sede_id is None:
            return _hand(
                "no stored order to write",
                ctx={"pending_question": None},
                context=inp.context,
            )
        return _ok(
            [Waiting(kind="writing")],
            ConversationState.CARGANDO_LABWIN,
            {"pending_question": None},
            effects=[
                Effect(
                    "enqueue_write",
                    {
                        "tenant_slug": inp.tenant_slug,
                        "conversation_id": inp.conversation_id,
                        "order_id": str(order_id),
                        "sede_id": sede_id,
                    },
                )
            ],
        )
    if is_no(text):
        return _ok(
            [AskSlot(slot="correction", mode="open")],
            ConversationState.CORRIGIENDO_DATOS,
            {"confirm_attempts": 0, "correct_attempts": 0},
        )
    moved = inp.stated_sede_now
    if moved is not None and moved != inp.context.get("order_sede_id"):
        sede = _sede(kn, moved)
        if sede is not None:
            confirm = _confirm_list(kn, sede.name, dni_last4(dni_in_play(inp.context)))
            confirm = confirm.model_copy(update={"note": ORDER_SEDE_CHANGED.format(sede=sede.name)})
            return _ok(
                [confirm],
                ConversationState.CONFIRMANDO_ALTA,
                {
                    "order_sede_id": sede.id,
                    "confirm_attempts": 0,
                    PENDING_CONFIRM_KEY: None,
                },
            )
    confirm = _confirm_list(
        kn,
        _sede_name(kn, inp.context.get("order_sede_id")),
        dni_last4(dni_in_play(inp.context)),
    )
    asked = _with_deviation(inp, kn, [confirm], ConversationState.CONFIRMANDO_ALTA, {})
    if asked is not None:
        return asked
    attempts = int(inp.context.get("confirm_attempts", 0)) + 1
    if attempts < MAX_ATTEMPTS["confirmar"]:
        unclear = _confirm_list(
            kn,
            _sede_name(kn, inp.context.get("order_sede_id")),
            dni_last4(dni_in_play(inp.context)),
        )
        unclear = unclear.model_copy(update={"unclear": True})
        return _ok(
            [unclear],
            ConversationState.CONFIRMANDO_ALTA,
            {"confirm_attempts": attempts},
        )
    return _hand(
        "write confirmation unclear after 3 attempts",
        template="confirm_declined",
        ctx={"pending_question": None, "confirm_attempts": 0},
        context=inp.context,
    )


def _decide_correction_text(inp: TurnInput, kn: TurnKnowledge) -> TurnDecision:
    text = inp.text or ""
    field = match_correction(text)
    if field is None:
        asked = _with_deviation(
            inp,
            kn,
            [AskSlot(slot="correction", mode="open")],
            ConversationState.CORRIGIENDO_DATOS,
            {},
        )
        if asked is not None:
            return asked
        attempts = int(inp.context.get("correct_attempts", 0)) + 1
        if attempts < MAX_ATTEMPTS["corregir"]:
            return _ok(
                [AskSlot(slot="correction", mode="open", retry=True)],
                ConversationState.CORRIGIENDO_DATOS,
                {"correct_attempts": attempts},
            )
        return _hand(
            "correction field not resolved after 3 attempts",
            template="correction_give_up",
            ctx={"correct_attempts": 0, "pending_question": None},
            context=inp.context,
        )
    cleared = {"sede": "order_sede_id", "dni": "order_document_number"}[field]
    pad = load_scratchpad(inp.context)
    pad.forget(field)
    dropped = {
        cleared: None,
        "correct_attempts": 0,
        PENDING_CONFIRM_KEY: None,
        SCRATCHPAD_KEY: pad.as_context(),
    }
    return _advance(inp, kn, {**inp.context, **dropped}, dropped)


def _settle_coverage(
    inp: TurnInput,
    kn: TurnKnowledge,
    entry: CoverageEntry,
    dni: str | None,
    extra: dict | None = None,
) -> TurnDecision:
    persistence = {
        "order_coverage": {
            "name": entry.name,
            "conditions_text": entry.conditions_text,
            "requires_authorization": entry.requires_authorization,
            "order_validity_days": entry.order_validity_days,
        },
        "order_document_number": dni,
        "order_photo_attempts": 0,
        "pending_question": None,
        "pending_insurer_candidates": [],
        PENDING_CONFIRM_KEY: None,
        **(extra or {}),
    }
    if kn.gates_unavailable and not kn.gates_report_only:
        return _hand(
            "gate tables unavailable",
            template="gates_unavailable",
            ctx=persistence,
            context=inp.context,
        )
    report = kn.gates_report
    if report is not None and report.critical and not kn.gates_report_only:
        decision = _hand(
            f"critical gate finding: {report.findings}",
            template="gates_failed",
            ctx=persistence,
            context=inp.context,
        )
        decision.effects.append(Effect("validated_data", report.validated_data or {}))
        return decision
    merged = {**inp.context, **persistence}
    decision = _advance(inp, kn, merged, persistence)
    if report is not None and report.validated_data is not None:
        decision.effects.append(Effect("validated_data", report.validated_data))
    return decision


def _advance(
    inp: TurnInput, kn: TurnKnowledge, context: dict, filled: dict | None = None
) -> TurnDecision:
    filled = dict(filled or {})
    pad = load_scratchpad(context)
    sede_id = context.get("order_sede_id")
    names = _sedes_names(kn)
    if sede_id is None:
        remembered = _remembered_sede(kn, pad)
        if remembered is not None:
            sede, source = remembered
            if source is FactSource.INFERRED:
                return _ok(
                    [
                        AskSlot(
                            slot="sede",
                            mode="confirm_inferred",
                            inferred_label=sede.name,
                            sede_names=names,
                        )
                    ],
                    ConversationState.ELIGIENDO_SEDE,
                    _overlay(
                        filled,
                        pending_question="sede",
                        deviation_count=0,
                        **{PENDING_CONFIRM_KEY: {"field": "sede", "value": sede.id}},
                    ),
                )
            sede_id = sede.id
            filled["order_sede_id"] = sede.id
    if sede_id is None:
        return _ok(
            [AskSlot(slot="sede", mode="open", sede_names=names)],
            ConversationState.ELIGIENDO_SEDE,
            _overlay(
                filled,
                pending_question="sede",
                deviation_count=0,
                **{PENDING_CONFIRM_KEY: None},
            ),
        )
    dni = dni_in_play(context, pad)
    if dni is None:
        inferred = pad.value_of("dni", FactSource.INFERRED)
        if inferred:
            return _ok(
                [AskSlot(slot="dni", mode="confirm_inferred", dni_last4=dni_last4(str(inferred)))],
                ConversationState.PIDIENDO_DATOS,
                _overlay(
                    filled,
                    pending_question="dni",
                    order_sede_id=sede_id,
                    deviation_count=0,
                    **{PENDING_CONFIRM_KEY: {"field": "dni", "value": inferred}},
                ),
            )
        return _ok(
            [AskSlot(slot="dni", mode="open")],
            ConversationState.PIDIENDO_DATOS,
            _overlay(
                filled,
                pending_question="dni",
                order_sede_id=sede_id,
                deviation_count=0,
                **{PENDING_CONFIRM_KEY: None},
            ),
        )
    return _after_dni(inp, kn, context, sede_id, dni, filled)


def _after_dni(
    inp: TurnInput,
    kn: TurnKnowledge,
    context: dict,
    sede_id,
    dni: str,
    filled: dict,
) -> TurnDecision:
    sede = _sede(kn, sede_id)
    context_updates = {
        "order_preparation": kn.preparation,
        "order_patient_status": kn.patient_status,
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
        **filled,
    }
    if kn.write_wired:
        confirm = _confirm_list(kn, sede.name if sede else "", dni_last4(dni))
        return _ok(
            [confirm],
            ConversationState.CONFIRMANDO_ALTA,
            {**context_updates, "pending_question": "confirmar"},
        )
    coverage = context.get("order_coverage") or {}
    return _ok(
        [
            Closing(
                sede_name=sede.name if sede else "(sede pendiente)",
                coverage_name=coverage.get("name"),
                conditions_text=coverage.get("conditions_text"),
                requires_authorization=bool(coverage.get("requires_authorization")),
                order_validity_days=coverage.get("order_validity_days"),
                preparation=kn.preparation or context.get("order_preparation"),
                opening_hours=(sede.opening_hours if sede else None) or None,
            )
        ],
        ConversationState.CONSULTA_GENERAL,
        context_updates,
    )


def _confirm_list(kn: TurnKnowledge, sede_name: str, last4: str) -> ConfirmList:
    extraction = kn.extraction
    names = [
        practice.name.strip()
        for practice in (extraction.practices if extraction is not None else [])
        if practice.name and practice.name.strip()
    ]
    unread = int(extraction.unread_practice_count or 0) if extraction is not None else 0
    return ConfirmList(practices=names, sede=sede_name, dni_last4=last4, unread_count=unread)


def _with_deviation(
    inp: TurnInput,
    kn: TurnKnowledge,
    reask: list[DialogueAct],
    state: ConversationState,
    ctx: dict,
) -> TurnDecision | None:
    verdict = kn.deviation
    if verdict is None or verdict.kind not in ("pregunta", "fuera_de_alcance"):
        return None
    if not (verdict.reply_text or "").strip():
        return None
    asked = int(inp.context.get("deviation_count", 0))
    if asked >= MAX_DEVIATIONS:
        return None
    return _ok(
        [AnswerFaq(kind="deviation", payload={"text": verdict.reply_text.strip()}), *reask],
        state,
        {**ctx, "deviation_count": asked + 1},
    )


def _hours_payload(inp: TurnInput, kn: TurnKnowledge) -> dict:
    mention = None
    if inp.proposal is not None:
        mention = inp.proposal.entities.sede_mention
    sedes = list(kn.tenant.sedes) if kn.tenant else []
    sede = match_sede(mention or inp.text or "", sedes)
    if sede is None:
        return {}
    return {"sede_name": sede.name, "hours": sede.opening_hours, "address": sede.address}


def _coverage_payload(inp: TurnInput, kn: TurnKnowledge) -> dict:
    mention = None
    if inp.proposal is not None:
        mention = inp.proposal.entities.insurer_mention
    entry = _entry_by_name(kn, mention) if mention else None
    if entry is None and mention and kn.coverage_entries:
        match = match_insurer(kn.coverage_entries, mention)
        entry = match.entry if match is not None else None
    if entry is None:
        return {"insurer_name": mention}
    return {
        "insurer_name": entry.name,
        "conditions_text": entry.conditions_text,
    }


def _needs_retake(extraction: OrderExtraction) -> bool:
    return not extraction.is_medical_order or not extraction.practices


def _remembered_sede(kn: TurnKnowledge, pad: Scratchpad) -> tuple[SedeConfig, FactSource] | None:
    fact = pad.get("sede")
    if fact is None:
        return None
    sede = _sede(kn, fact.value)
    return (sede, fact.source) if sede is not None else None


def _sede(kn: TurnKnowledge, sede_id) -> SedeConfig | None:
    if kn.tenant is None or sede_id is None:
        return None
    return kn.tenant.get_sede(sede_id)


def _sede_name(kn: TurnKnowledge, sede_id) -> str:
    sede = _sede(kn, sede_id)
    return sede.name if sede else ""


def _sedes_names(kn: TurnKnowledge) -> str:
    if kn.tenant is None:
        return ""
    return ", ".join(s.name for s in kn.tenant.sedes)


def _entry_by_name(kn: TurnKnowledge, name) -> CoverageEntry | None:
    if not name or not kn.coverage_entries:
        return None
    key = normalize(str(name))
    for entry in kn.coverage_entries:
        if normalize(entry.name) == key:
            return entry
    match = match_insurer(kn.coverage_entries, str(name))
    return match.entry if match is not None else None


def _candidate_entries(kn: TurnKnowledge, names: list[str]) -> list[CoverageEntry]:
    by_name = {e.name: e for e in (kn.coverage_entries or [])}
    return [by_name[name] for name in names if name in by_name]


def _overlay(filled: dict, **keys) -> dict:
    """Question-specific context wins over what the caller already filled.

    `_settle_coverage` clears `pending_confirm` in `filled`; an inferred-sede
    yes/no must put its own pending back on top, the same way the old
    `_settle_coverage` merged `{**persistence, **decision.context_updates}`.
    """
    return {**filled, **keys}


def _ok(
    acts: list[DialogueAct],
    state: ConversationState | None = None,
    ctx: dict | None = None,
    *,
    effects: list[Effect] | None = None,
    derive: bool = False,
    reason: str = "",
) -> TurnDecision:
    fx = list(effects or [])
    if ctx:
        fx.insert(0, Effect("context", ctx))
    return TurnDecision(acts=acts, state_target=state, effects=fx, derive=derive, reason=reason)


def _hand(
    reason: str,
    *,
    template: str | None = None,
    mention: str | None = None,
    ctx: dict | None = None,
    context: dict | None = None,
) -> TurnDecision:
    dossier = masked_fields(load_scratchpad(context or {}))
    return _ok(
        [Handoff(reason=reason, dossier=dossier, template=template, mention=mention)],
        derive=True,
        reason=reason,
        ctx=ctx,
    )


def unpack_effects(decision: TurnDecision) -> tuple[dict, list[tuple[str, dict]], dict | None]:
    """Split a policy decision's effects into inbound's `_Decision` fields."""
    context_updates: dict = {}
    outbox: list[tuple[str, dict]] = []
    validated: dict | None = None
    for effect in decision.effects:
        if effect.type == "context":
            context_updates.update(effect.payload)
        elif effect.type == "enqueue_extract":
            outbox.append((OUTBOX_TYPE_ORDER_EXTRACT, dict(effect.payload)))
        elif effect.type == "enqueue_write":
            outbox.append((OUTBOX_TYPE_LABWIN_CREATE, dict(effect.payload)))
        elif effect.type == "validated_data":
            validated = dict(effect.payload)
    return context_updates, outbox, validated
