"""Insurer matching: verbatim text → a unique coverage-sheet entry, or not.

The chain is deterministic (AGENTS.md principle 1: the model never picks the row):

1. Exact normalized match on name or acronym (ADR 0008). «Sigla» may hold
   several names separated by commas, each one an acronym (ADR 0105).
2. Unambiguous prefix, for common short names ("PAMI" → "PAMI UGL X - XXXVII").
3. A sheet name or acronym followed by a plan ("OSDE 210" → OSDE,
   "Swiss Medical SMG20" → SWISS MEDICAL). The longest name wins; a tie is
   ambiguous (ADR 0063).
4. When none of those matched, the same three after a leading «Obra social»,
   «O.S.» or «OS» («OBRA SOCIAL LUIS PASTEUR» → the row with acronym LUIS
   PASTEUR; ADR 0063 amendment, 2026-10-19).

A shared acronym is a unique hit only when exactly one of those rows has that
name ("OSDE" → the row named OSDE). Several remaining rows are ``candidates``.
Zero rows is ``None``. No fuzzy step (ADR 0049–0051).

`insurer_candidates` is a separate, wider search for the chat only: the rows
whose name holds every word the patient wrote ("farmacéuticos" → ASOCIACION
MUTUAL FARMACEUTICOS…). It never settles a row; the patient picks one from a
WhatsApp list (ADR 0078). `rival_entries` is the chat's second look at a
match by name: other rows sharing its most distinctive word («empleados de
farmacia» is ADEF by name, and FATFA is PERSONAL DE FARMACIA).
"""

from dataclasses import dataclass
from typing import Literal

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


# Words an order or a patient puts before an insurer the sheet names without
# them. Only tried when the text as written matched nothing.
_GENERIC_PREFIXES = ("obra social ", "o.s. ", "o. s. ", "os ")


def match_insurer(entries: list[CoverageEntry], query: str) -> InsurerMatch | None:
    query = normalize(query)
    if not query:
        return None
    match = _match_strict(entries, query)
    if match is not None:
        return match
    for prefix in _GENERIC_PREFIXES:
        if query.startswith(prefix):
            rest = query[len(prefix) :].strip()
            return _match_strict(entries, rest) if rest else None
    return None


def _match_strict(entries: list[CoverageEntry], query: str) -> InsurerMatch | None:
    """Steps 1–3 on an already normalized query."""
    exact = [
        entry
        for entry in entries
        if query == normalize(entry.name) or query in _acronym_keys(entry)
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
            or any(acronym.startswith(query) for acronym in _acronym_keys(entry))
        ]
        if len(prefix) == 1:
            return InsurerMatch(entry=prefix[0])
        if len(prefix) >= 2:
            return InsurerMatch(candidates=tuple(prefix))

    return _match_with_plan(entries, query)


def _acronym_keys(entry: CoverageEntry) -> list[str]:
    return [normalize(acronym) for acronym in entry.acronyms]


# A name shorter than this followed by anything is too loose ("OS 210").
_MIN_PLAN_BASE = 3


def _match_with_plan(entries: list[CoverageEntry], query: str) -> InsurerMatch | None:
    """The written insurer is a sheet row plus a plan suffix."""
    best_len = 0
    best: list[CoverageEntry] = []
    for entry in entries:
        for base in (normalize(entry.name), *_acronym_keys(entry)):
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
_GENERIC_WORDS = frozenset({"obra", "obras", "social", "sociales", "prepaga", "os", "mi", "es"})

# A WhatsApp list holds ten rows; one is «Ninguna de estas».
MAX_INSURER_CANDIDATES = 9

# A word in more sheet rows than this does not tell rows apart («salud»,
# «personal»): no rivals from it.
MAX_RIVAL_WORD_ROWS = 3


def insurer_candidates(entries: list[CoverageEntry], query: str) -> list[CoverageEntry] | None:
    """Rows whose name or acronym contains every word of `query` as a whole
    word, spelling aside (plural, gender, accents). For a WhatsApp list the
    patient picks from (ADR 0078); never a match by itself.

    Returns None when the words fit more rows than a list holds: the patient
    has to be more specific. An empty list is no row at all."""
    words = _query_words(query)
    if not words:
        return []
    found = [entry for entry in entries if all(w in _row_words(entry) for w in words)]
    if len(found) > MAX_INSURER_CANDIDATES:
        return None
    return found


def rival_entries(
    entries: list[CoverageEntry], query: str, found: list[CoverageEntry]
) -> list[CoverageEntry]:
    """Other rows a patient who wrote `query` may mean, besides the rows it
    `found` (a match by name, or `insurer_candidates`) — ADR 0078. Typing
    an acronym is precise: no rivals. Otherwise the query's rarest word in
    the sheet decides — «farmacia» is in two rows, «empleados» in four,
    «personal» in twenty — and every other row holding it is a rival. A word
    only the found rows hold means there are none, and so does one too
    common to tell rows apart (`MAX_RIVAL_WORD_ROWS`)."""
    if any(normalize(query) in _acronym_keys(e) for e in found):
        return []
    row_words = [_row_words(entry) for entry in entries]
    frequency: dict[str, int] = {}
    for words in row_words:
        for word in words:
            frequency[word] = frequency.get(word, 0) + 1
    asked = {w for w in _query_words(query) if frequency.get(w)}
    if not asked:
        return []
    rarest = min(frequency[w] for w in asked)
    if rarest > MAX_RIVAL_WORD_ROWS:
        return []
    distinctive = {w for w in asked if frequency[w] == rarest}
    names = {e.name for e in found}
    return [
        entry
        for entry, words in zip(entries, row_words, strict=True)
        if entry.name not in names and distinctive & words
    ]


def _query_words(query: str) -> list[str]:
    return [
        key
        for key in (
            spelling_key(word) for word in normalize(query).split() if word not in _GENERIC_WORDS
        )
        if key
    ]


def _row_words(entry: CoverageEntry) -> set[str]:
    words: set[str] = set()
    for text in (entry.name, *entry.acronyms):
        words.update(spelling_key(word) for word in normalize(text).replace("-", " ").split())
    words.discard("")
    return words


@dataclass(frozen=True)
class ChatInsurer:
    """What the chat does with an insurer the patient wrote (ADR 0078):
    `settled` on `entries[0]`, a `list` of `entries` to pick from, ask them
    to be more specific (`too_many`), or say it is not on the sheet (`none`).
    The bot and the panel's «Probar» both read it, so they cannot disagree."""

    kind: Literal["settled", "list", "too_many", "none"]
    entries: tuple[CoverageEntry, ...] = ()


def chat_insurer(entries: list[CoverageEntry], query: str, *, tapped: bool = False) -> ChatInsurer:
    """`match_insurer`, widened for the chat: a match by name with rivals
    becomes a list, as do rows sharing the name or holding every word of it,
    plus the rows sharing its most distinctive word. A name the patient
    tapped on a list settles. The photo read uses `match_insurer` alone."""
    match = match_insurer(entries, query)
    if match is not None and match.entry is not None:
        if tapped or not rival_entries(entries, query, [match.entry]):
            return ChatInsurer("settled", (match.entry,))
        found = [match.entry]
    elif match is not None and match.candidates:
        found = list(match.candidates)
    else:
        candidates = insurer_candidates(entries, query)
        if candidates is None:
            return ChatInsurer("too_many")
        if not candidates:
            return ChatInsurer("none")
        found = candidates
    if not tapped:
        found += rival_entries(entries, query, found)
    if len(found) > MAX_INSURER_CANDIDATES:
        return ChatInsurer("too_many")
    return ChatInsurer("list", tuple(found))
