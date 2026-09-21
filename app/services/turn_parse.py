"""Pure parsers the turn policy uses. No I/O, no acts.

``decide()`` still lives in ``turn``. These helpers turn free text (or a
photo extraction) into a value or nothing. Callers that already import them
from ``app.services.turn`` keep working; that module re-exports this one.
"""

from __future__ import annotations

import re

from app.domain.order import OrderExtraction
from app.domain.scratchpad import FactSource, Scratchpad
from app.domain.tenant import Sede as SedeConfig
from app.domain.turn import TurnIntent, TurnProposal
from app.providers.knowledge import CoverageEntry, normalize

PENDING_CONFIRM_KEY = "pending_confirm"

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

_PRICE_HINTS = ("valor", "precio", "cuanto", "cuesta", "costo", "importe")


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
    """Resolve free text against tenant sedes. Ambiguous or unknown → None."""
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
    """True when the patient says they pay out of pocket / have no insurer."""
    q = normalize(text)
    if "particular" in q:
        return True
    if q in ("no", "ninguna", "ninguna obra social", "ninguna prepaga", "sin obra social"):
        return True
    return ("no tengo" in q or "no cuento con" in q) and any(
        word in q for word in ("obra", "social", "prepaga", "cobertura")
    )


def particular_price_asked(text: str | None, proposal: TurnProposal | None) -> bool:
    """True when this message asks what it costs as particular.

    Distinct from ``is_particular_reply`` (how they pay). We do not have a
    price today — the brief carries ``particular_price=null``.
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
    """``sede`` or ``dni`` if the patient named one field to change, else None."""
    q = normalize(text)
    wants_sede = any(word in q for word in ("sede", "sucursal", "lugar", "direccion"))
    wants_dni = any(word in q for word in ("dni", "documento", "numero de documento"))
    if wants_sede and not wants_dni:
        return "sede"
    if wants_dni and not wants_sede:
        return "dni"
    return None


def pending_confirm(context: dict, field: str):
    """Inferred value waiting on yes/no for ``field``, or None."""
    pending = context.get(PENDING_CONFIRM_KEY) or {}
    if not isinstance(pending, dict) or pending.get("field") != field:
        return None
    return pending.get("value")


def dni_in_play(context: dict, scratchpad: Scratchpad) -> str | None:
    """Stated DNI on the paper, else the one stored for the order."""
    return scratchpad.value_of("dni", FactSource.STATED) or context.get("order_document_number")


def dni_last4(dni: str | None) -> str | None:
    """Last four digits for confirmation copy, or None."""
    if not dni:
        return None
    digits = "".join(c for c in str(dni) if c.isdigit())
    if len(digits) < 4:
        return None
    return digits[-4:]


def extraction_needs_retake(extraction: OrderExtraction) -> bool:
    """True when the photo is not a usable medical order (no practices)."""
    return not extraction.is_medical_order or not extraction.practices


def coverage_dict(entry: CoverageEntry) -> dict:
    """Persistable slice of a coverage-sheet row."""
    return {
        "name": entry.name,
        "conditions_text": entry.conditions_text,
        "requires_authorization": entry.requires_authorization,
        "order_validity_days": entry.order_validity_days,
    }
