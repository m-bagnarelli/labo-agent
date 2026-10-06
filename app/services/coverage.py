"""Insurer matching: verbatim text → a unique coverage-sheet entry, or not.

The chain is deterministic (the LLM proposes, the code disposes):

1. Exact normalized match on name or acronym (ADR 0008).
2. Unambiguous prefix, for common short names ("PAMI" → "PAMI UGL X - XXXVII").
3. A sheet name or acronym followed by a plan ("OSDE 210" → OSDE,
   "Swiss Medical SMG20" → SWISS MEDICAL). The longest name wins; a tie is
   ambiguous (ADR 0063).

A shared acronym is a unique hit only when exactly one of those rows has that
name ("OSDE" → the row named OSDE). Several remaining rows are ``candidates``.
Zero rows is ``None``. No fuzzy step (ADR 0049–0051).

`insurer_candidates` is a separate, wider search for the chat only: the rows
whose name holds every word the patient wrote ("farmacéuticos" → ASOCIACION
MUTUAL FARMACEUTICOS…). It never settles a row; the patient picks one from a
WhatsApp list (ADR 0078).
"""

from dataclasses import dataclass

from app.providers.knowledge import CoverageEntry, normalize
from app.services.gates import spelling_key


@dataclass(frozen=True)
class InsurerMatch:
    """Unique ``entry``, or ``candidates`` when more than one row hits.

    Exactly one of the fields is set. Neither (the function returns None)
    means no sheet row.
    """

    entry: CoverageEntry | None = None
    candidates: tuple[CoverageEntry, ...] = ()


def match_insurer(entries: list[CoverageEntry], query: str) -> InsurerMatch | None:
    query = normalize(query)
    if not query:
        return None

    exact = [
        entry
        for entry in entries
        if query == normalize(entry.name) or (entry.acronym and query == normalize(entry.acronym))
    ]
    if len(exact) == 1:
        return InsurerMatch(entry=exact[0])
    if exact:
        named = [entry for entry in exact if query == normalize(entry.name)]
        if len(named) == 1:
            return InsurerMatch(entry=named[0])
        return InsurerMatch(candidates=tuple(exact))

    if len(query) >= 3:
        prefix = [
            entry
            for entry in entries
            if normalize(entry.name).startswith(query)
            or (entry.acronym and normalize(entry.acronym).startswith(query))
        ]
        if len(prefix) == 1:
            return InsurerMatch(entry=prefix[0])
        if len(prefix) >= 2:
            return InsurerMatch(candidates=tuple(prefix))

    return _match_with_plan(entries, query)


# A name shorter than this followed by anything is too loose ("OS 210").
_MIN_PLAN_BASE = 3


def _match_with_plan(entries: list[CoverageEntry], query: str) -> InsurerMatch | None:
    """The written insurer is a sheet row plus a plan suffix."""
    best_len = 0
    best: list[CoverageEntry] = []
    for entry in entries:
        for base in (normalize(entry.name), normalize(entry.acronym or "")):
            if len(base) < _MIN_PLAN_BASE or not query.startswith(base + " "):
                continue
            if len(base) > best_len:
                best_len, best = len(base), [entry]
            elif len(base) == best_len and entry not in best:
                best.append(entry)
    if len(best) == 1:
        return InsurerMatch(entry=best[0])
    if best:
        return InsurerMatch(candidates=tuple(best))
    return None


# How a patient names an insurer without naming it: «la obra social de los
# farmacéuticos». Dropped before the words are looked up in the sheet.
_GENERIC_WORDS = frozenset(
    {"obra", "obras", "social", "sociales", "prepaga", "os", "mi", "es", "una", "uno"}
)

# A WhatsApp list holds ten rows; one is «Ninguna de estas».
MAX_INSURER_CANDIDATES = 9


def insurer_candidates(entries: list[CoverageEntry], query: str) -> list[CoverageEntry] | None:
    """Rows whose name or acronym contains every word of `query` as a whole
    word, spelling aside (plural, gender, accents). For a WhatsApp list the
    patient picks from (ADR 0078); never a match by itself.

    Returns None when the words fit more rows than a list holds: the patient
    has to be more specific. An empty list is no row at all."""
    words = [
        key
        for key in (
            spelling_key(word) for word in normalize(query).split() if word not in _GENERIC_WORDS
        )
        if key
    ]
    if not words:
        return []
    found: list[CoverageEntry] = []
    for entry in entries:
        keys = set()
        for text in (entry.name, entry.acronym or ""):
            keys.update(spelling_key(word) for word in normalize(text).replace("-", " ").split())
        if all(word in keys for word in words):
            found.append(entry)
    if len(found) > MAX_INSURER_CANDIDATES:
        return None
    return found
