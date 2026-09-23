"""Insurer matching: verbatim text → a unique coverage-sheet entry, or not.

The chain is deterministic (the LLM proposes, the code disposes):

1. Exact normalized match on name or acronym (ADR 0008).
2. Unambiguous prefix, for common short names ("PAMI" → "PAMI UGL X - XXXVII").
3. A sheet name or acronym followed by a plan ("OSDE 210" → OSDE,
   "Swiss Medical SMG20" → SWISS MEDICAL). The longest name wins; a tie is
   ambiguous (ADR 0063).

A shared acronym is a unique hit only when exactly one of those rows has that
name ("OSDE" → the row named OSDE). Several remaining rows are ``candidates``
(policy re-asks open, no menu). Zero rows is ``None`` (policy says we do not
take that insurer). No fuzzy step (ADR 0049–0051).
"""

from dataclasses import dataclass

from app.providers.knowledge import CoverageEntry, normalize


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
