"""Insurer matching for order extractions: the extracted (verbatim) insurer
text → at most one curated coverage-sheet entry.

The chain is deterministic and ordered (the LLM proposes, the code disposes):

1. Exact normalized match on name or acronym (same rules as ADR 0008).
2. Unambiguous prefix, for common short names ("PAMI" → "PAMI UGL X - XXXVII").
   A prefix shared by a few entries yields them as candidates — the patient is
   asked to pick, the code never guesses which plan they meant.
3. Fuzzy match (`difflib`, stdlib) for typos and loose transcriptions from the
   photo ("osdee", "swis medical" → "SWISS MEDICAL").

Anything else returns None: unknown coverage is never invented — the
conversation derives to a human.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from difflib import get_close_matches

from app.providers.knowledge import CoverageEntry, normalize

# Deliberately strict: a fuzzy false positive shows a patient the wrong
# insurer's conditions, which is worse than asking.
FUZZY_CUTOFF = 0.75
# Above this many candidates the question becomes a menu, not a clarification.
MAX_CANDIDATES = 3

# Filler around the answer to "which of these?" — "la 210", "el segundo".
# Narrower than the sede equivalent on purpose: a word dropped here could be
# the very token that tells two plans apart.
_ANSWER_FILLER = frozenset({"la", "el", "los", "las", "de", "del", "es", "mi", "soy", "tengo"})

# How people pick from a list they were just shown. Ordinals resolve to a
# position, and position is tried *after* every name-based rule: when a plan is
# literally called "OSDE 2", answering "2" means that plan, not the second row.
_POSITIONS: dict[str, int] = {
    "1": 0,
    "primera": 0,
    "primero": 0,
    "primer": 0,
    "2": 1,
    "segunda": 1,
    "segundo": 1,
    "3": 2,
    "tercera": 2,
    "tercero": 2,
    "tercer": 2,
}


@dataclass(frozen=True)
class InsurerMatch:
    """Outcome of matching one extracted insurer string. Exactly one of the
    fields is set; neither means "no match" (the caller derives to a human)."""

    entry: CoverageEntry | None = None
    candidates: tuple[CoverageEntry, ...] = ()


def match_insurer(entries: list[CoverageEntry], query: str) -> InsurerMatch | None:
    query = normalize(query)
    if not query:
        return None

    # 1. Exact (name or acronym). Several rows can share one acronym (the
    # client's sheet keeps "OSDE" on every OSDE plan): an exact hit is only a
    # match when it is unique; a shared acronym offers its rows as candidates.
    exact = [
        entry
        for entry in entries
        if query == normalize(entry.name) or (entry.acronym and query == normalize(entry.acronym))
    ]
    if len(exact) == 1:
        return InsurerMatch(entry=exact[0])
    if 2 <= len(exact) <= MAX_CANDIDATES:
        return InsurerMatch(candidates=tuple(exact))

    # 2. Prefix (queries under 3 chars never take the tolerant branch — ADR 0008).
    if len(query) >= 3:
        prefix = [
            entry
            for entry in entries
            if normalize(entry.name).startswith(query)
            or (entry.acronym and normalize(entry.acronym).startswith(query))
        ]
        if len(prefix) == 1:
            return InsurerMatch(entry=prefix[0])
        if 2 <= len(prefix) <= MAX_CANDIDATES:
            return InsurerMatch(candidates=tuple(prefix))
        # Too many prefix hits: the query is vaguer than a menu can fix.

    # 3. Fuzzy over names and acronyms (both labels map back to their entry).
    by_label: dict[str, CoverageEntry] = {}
    for entry in entries:
        by_label.setdefault(normalize(entry.name), entry)
        if entry.acronym:
            by_label.setdefault(normalize(entry.acronym), entry)
    close = get_close_matches(query, list(by_label), n=MAX_CANDIDATES, cutoff=FUZZY_CUTOFF)
    found: list[CoverageEntry] = []
    for label in close:
        entry = by_label[label]
        if entry.name not in {e.name for e in found}:  # name+acronym can hit one entry twice
            found.append(entry)
    if len(found) == 1:
        return InsurerMatch(entry=found[0])
    if found:
        return InsurerMatch(candidates=tuple(found))
    return None


def match_candidate(candidates: Sequence[CoverageEntry], text: str) -> CoverageEntry | None:
    """Resolve the patient's pick from the shortlist we just showed them.

    Different problem from `match_insurer`, and it deserves its own rules. There
    the query is a name read off a photo, matched against the whole sheet. Here
    the patient is choosing from three lines on their screen, and they answer
    the way people answer a list: with the part that differs ("210"), with
    filler in front ("la 210"), or by position ("la primera").

    Order matters, and name always beats position: if one of the plans is
    called "OSDE 2", answering "2" means that plan, not the second row. Only
    once no name rule has fired does a bare ordinal count as a position.

    None means the answer did not resolve — the caller re-asks.
    """
    if not candidates:
        return None
    query = normalize(text)
    if not query:
        return None

    # 1. The ordinary chain, restricted to the shortlist: exact, prefix, fuzzy.
    match = match_insurer(list(candidates), text)
    if match is not None and match.entry is not None:
        return match.entry

    # 2. The distinguishing tokens. "la 210" against "OSDE 210" / "OSDE 310":
    # drop the filler, and ask which candidates contain everything that is left.
    tokens = {t for t in query.split() if t not in _ANSWER_FILLER}
    if tokens:
        hits = [
            entry
            for entry in candidates
            if tokens <= set(normalize(entry.name).split())
            or (entry.acronym and tokens <= set(normalize(entry.acronym).split()))
        ]
        if len(hits) == 1:
            return hits[0]

    # 3. Position, last. A bare ordinal, or an ordinal wrapped in filler.
    if len(tokens) == 1:
        index = _POSITIONS.get(next(iter(tokens)))
        if index is not None and index < len(candidates):
            return candidates[index]
    return None
