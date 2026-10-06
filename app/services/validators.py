"""Turn validators: a claim the patient (or a model) made → a fact, or nothing.

Phase 2 of the mostrador redesign. The interpreter reads every text turn into
a `TurnProposal` (ADR 0030) and the entities it returns are *claims*: a number
the patient presented as a document, a place they named, an insurer as they
wrote it, the studies they mentioned. Before any of that is written to the
scratchpad — and long before it reaches LabWin — deterministic code decides
whether it is usable (AGENTS.md principle 1).

Everything here is pure: text and tables in, a value or None out. No I/O, no
state, no model. Fetching the coverage sheet and the Nomen table stays with
the caller, which is what makes these callable from a turn and from the
replay tool alike.

Nothing is guessed. "Wilde o Quilmes" is ambiguous and resolves to nothing,
not to Wilde; a number sitting next to "tel" is not a document; a study the
nomenclator does not know comes back unmatched rather than approximated. The
cost of a missing fact is one question; the cost of a wrong one is a patient
registered against somebody else's identity.
"""

import re
from dataclasses import dataclass

from app.domain.tenant import Sede
from app.providers.knowledge import CoverageEntry, normalize
from app.services.coverage import InsurerMatch, match_insurer
from app.services.gates import (
    covered_by,
    is_administrative_practice,
    resolve_nomen,
    spelling_key,
)

__all__ = [
    "AMBIGUOUS",
    "Ambiguous",
    "InsurerMatch",
    "MatchedPractice",
    "PracticeMatches",
    "claimed_practice_names",
    "match_insurer",
    "match_practices",
    "resolve_insurer",
    "resolve_sede",
    "suggest_practice",
    "validate_dni",
]


# -- DNI ----------------------------------------------------------------------

# An Argentine DNI is 7 or 8 digits. Narrower than `_extract_dni` in
# app/services/inbound.py (6–9), and deliberately so: that one reads the answer
# to "¿me pasás tu DNI?", where the patient is unambiguously handing us a
# document. This one reads *any* turn, including turns about phone numbers,
# affiliate cards and opening hours, so it only accepts the shape that can
# only be a document.
DNI_MIN_DIGITS = 7
DNI_MAX_DIGITS = 8

# One run of digits, tolerating the dots or spaces Argentines write as thousand
# separators inside a single number ("30.111.222"). Same shape as the runs
# masked in app/domain/turn.py, so what the log redacts and what this reads are
# the same thing.
_DIGIT_RUN_RE = re.compile(r"\d+(?:[. ]\d{3})+|\d+")

# Words that, near a number, say it is not a document. Prefix forms on
# purpose: "tel", "telefono", "celu", "celular", "credencial", "afiliada",
# "socio" and "horas" all disqualify, and the word boundary keeps "cel" from
# matching inside an unrelated word.
_NOT_A_DNI_RE = re.compile(
    r"\b(tel|tels|telefon\w*|cel|celu|celus|celular\w*|whatsapp|wpp|wsp|"
    r"credencial\w*|afiliad\w*|socio\w*|hs|hora|horas)\b"
)
# And the word that says it *is* one. The patient labelling their own number
# outranks any other cue in the message, which is what keeps "a las 8 hs, mi
# dni es 30111222" and "mi dni 30111222, mi cel 1131530825" readable: one
# sentence can hold both kinds of number.
_IS_A_DNI_RE = re.compile(r"\b(dni|dni's|documento|documentos|doc)\b")
# How far around a run those words are read. Behind: enough for "mi número de
# credencial es 12345678". Ahead: enough for "12345678 (celular)", but short —
# the next sentence is not context for this number.
_LOOKBEHIND = 30
_LOOKAHEAD = 14


def validate_dni(text: str | None = None, candidate: str | None = None) -> str | None:
    """A document number out of this turn, or None when there is no safe one.

    `candidate` is what the interpreter read as a DNI; `text` is the message it
    read it from. Both are used: the candidate says *which* number the patient
    presented as their document, the raw text is where the evidence against it
    lives ("tel", "credencial", a 10-digit run). With no candidate the text is
    scanned on its own, which is what happens when the interpreter is not
    wired or its call failed.

    None on anything doubtful, including two plausible numbers in one message:
    the flow asks, which costs a question. Guessing costs an order written
    against the wrong identity.
    """
    haystack = normalize(text or "")
    vetoed = _vetoed_numbers(haystack)

    if candidate is not None:
        digits = _digits(candidate)
        if not _is_dni_shaped(digits) or digits in vetoed:
            return None
        return digits

    found = {
        digits
        for digits in (_digits(run) for run in _DIGIT_RUN_RE.findall(haystack))
        if _is_dni_shaped(digits) and digits not in vetoed
    }
    return found.pop() if len(found) == 1 else None


def _digits(raw: str) -> str:
    return "".join(c for c in raw if c.isdigit())


def _is_dni_shaped(digits: str) -> bool:
    return DNI_MIN_DIGITS <= len(digits) <= DNI_MAX_DIGITS


def _vetoed_numbers(haystack: str) -> set[str]:
    """Digit runs in the message that context rules out as documents.

    The cue closest to the number wins. "Mi credencial es 40123456, mi DNI es
    30111222" holds one of each, and reading it as two vetoes — or as two
    documents — is how a patient ends up registered under their affiliate
    number.
    """
    vetoed: set[str] = set()
    for match in _DIGIT_RUN_RE.finditer(haystack):
        before = haystack[max(0, match.start() - _LOOKBEHIND) : match.start()]
        after = haystack[match.end() : match.end() + _LOOKAHEAD]
        labelled = _last_at(_IS_A_DNI_RE, before)
        denied = _last_at(_NOT_A_DNI_RE, before)
        if labelled is not None and (denied is None or labelled > denied):
            continue
        if denied is not None or _NOT_A_DNI_RE.search(after):
            vetoed.add(_digits(match.group()))
    return vetoed


def _last_at(pattern: re.Pattern[str], text: str) -> int | None:
    """Where the last match of `pattern` starts, or None."""
    last = None
    for match in pattern.finditer(text):
        last = match.start()
    return last


# -- sede ---------------------------------------------------------------------


class Ambiguous:
    """The mention named more than one sede and the patient has not chosen.

    A third answer next to a sede and None, because the two absences are not
    the same: nothing was named (ask which sede) versus several were (ask
    which of *these*). Phase 2 treats both as "still missing"; keeping them
    apart is what lets a later phase say "¿Wilde o Quilmes?" instead of
    starting the question over.
    """

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return "AMBIGUOUS"


AMBIGUOUS = Ambiguous()

# Words that carry no sede and would otherwise match everything.
_SEDE_STOP_TOKENS = frozenset(
    {
        "a",
        "atender",
        "atendo",
        "datos",
        "de",
        "el",
        "en",
        "la",
        "me",
        "por",
        "prueba",
        "sede",
        "sucursal",
        "voy",
    }
)


def resolve_sede(mention: str | None, sedes: list[Sede]) -> Sede | Ambiguous | None:
    """A sede mention → the tenant's sede, `AMBIGUOUS`, or None.

    Matched on the distinctive tokens of each sede name ("la del centro" →
    Sede Centro), the same rule the sede question has always used. Two sedes
    named in one breath ("Wilde o Quilmes") is `AMBIGUOUS` — never the first
    of them.
    """
    query = normalize(mention or "")
    if not query:
        return None
    hits = [sede for sede in sedes if any(token in query for token in _sede_tokens(sede))]
    if len(hits) == 1:
        return hits[0]
    if len(hits) > 1:
        return AMBIGUOUS
    return None


def _sede_tokens(sede: Sede) -> set[str]:
    return {
        token
        for token in normalize(sede.name).replace("(", " ").replace(")", " ").split()
        if token not in _SEDE_STOP_TOKENS
    }


# -- insurer ------------------------------------------------------------------


def resolve_insurer(entries: list[CoverageEntry], mention: str | None) -> CoverageEntry | None:
    """An insurer mention → the one coverage entry it can only be, or None.

    Delegates to `services/coverage.match_insurer` — the curated chain (exact,
    prefix) is not duplicated here — and keeps only the unique sheet row.
    Ambiguous or unknown mentions are None; policy asks open (ADR 0050).
    """
    if not (mention or "").strip():
        return None
    match = match_insurer(entries, mention or "")
    return match.entry if match is not None else None


# -- practices ----------------------------------------------------------------

# Categories a patient uses when they do not yet have a named study. Exact
# normalized phrases only — "hemograma" is a practice; "analisis de sangre"
# is not. ADR 0037: these never become `practices` and never justify "hacemos X".
_CATEGORY_PRACTICES = frozenset(
    {
        "analisis",
        "un analisis",
        "el analisis",
        "los analisis",
        "analisis de sangre",
        "un analisis de sangre",
        "el analisis de sangre",
        "analisis de orina",
        "un analisis de orina",
        "el analisis de orina",
        "analisis clinico",
        "analisis clinicos",
        "un analisis clinico",
        "estudio",
        "un estudio",
        "el estudio",
        "estudios",
        "los estudios",
        "sangre",
        "orina",
        "laboratorio",
        "rutina",
        "una rutina",
        "chequeo",
        "un chequeo",
    }
)


def claimed_practice_names(names: list[str] | None) -> list[str]:
    """Keep only strings that could be a named study.

    Drops categories ("análisis de sangre") so they never land on the form
    as `practices` and never go to Nomen as if they were one (ADR 0037).
    """
    out: list[str] = []
    seen: set[str] = set()
    for raw in names or []:
        claim = _practice_claim(raw)
        if not claim:
            continue
        key = normalize(claim)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(claim)
    return out


def _practice_claim(raw: str) -> str | None:
    name = (raw or "").strip()
    if not name or normalize(name) in _CATEGORY_PRACTICES:
        return None
    return name


@dataclass(frozen=True)
class MatchedPractice:
    """One practice named in chat, resolved to its LabWin nomenclator row."""

    as_written: str
    abbreviation: str | None
    codigo: str | None
    name: str | None


@dataclass(frozen=True)
class PracticeMatches:
    """What the nomenclator recognised, and what it did not."""

    matched: tuple[MatchedPractice, ...] = ()
    unmatched: tuple[str, ...] = ()
    # (as written, Nomen name) for unmatched names one typo away from a single
    # row. A question for the patient, never a match (ADR 0068).
    suggestions: tuple[tuple[str, str], ...] = ()
    # (as written, candidates as {"abbreviation", "name"}) for unmatched names
    # several practices fit (ADR 0071); a subset of `unmatched`.
    ambiguous: tuple[tuple[str, tuple[dict, ...]], ...] = ()

    @property
    def complete(self) -> bool:
        """Every practice named resolved. The sin-orden path may only proceed
        on a complete match: an unmatched study is a handoff, never a write
        with the study quietly dropped."""
        return bool(self.matched) and not self.unmatched


def match_practices(
    names: list[str],
    nomen_rows: list[dict],
    aliases: dict[str, tuple[str, ...]] | None = None,
) -> PracticeMatches:
    """Practices named in chat → LabWin's `Nomen` rows.

    What counts as a match is `services/gates.resolve_nomen`'s rule: the same
    nomenclator that gates an order read from a photo gates the studies a
    patient names out loud, so the two paths cannot disagree about what a
    study is: a study remembered as several practices is several matches
    under one name, and a study several practices fit is the one the patient
    already named another way (ADR 0079). The only difference is the input —
    a string somebody typed instead of a line a model read off paper. On top of that, the chat gets
    `suggestions` for unmatched names (`suggest_practice`): there is a patient
    to ask "¿te referís a…?", which a photo does not have.

    Empty `nomen_rows` matches nothing. That is the caller's cue that the
    table could not be read (`GatesUnavailable` territory), not that the
    patient named unknown studies.
    """
    matched: list[MatchedPractice] = []
    unmatched: list[str] = []
    suggestions: list[tuple[str, str]] = []
    ambiguous: list[tuple[str, tuple[dict, ...]]] = []
    several: list[tuple[str, tuple[dict, ...]]] = []
    for raw in names:
        name = (raw or "").strip()
        if not name:
            continue
        if is_administrative_practice(name, None):
            continue
        found = resolve_nomen(name, None, nomen_rows, aliases)
        if found.row is None:
            unmatched.append(name)
            if found.candidates:
                # Several practices fit: a typo suggestion would pick one of
                # them for the patient (ADR 0071).
                several.append((name, found.candidates))
                continue
            suggestion = suggest_practice(name, nomen_rows)
            if suggestion is not None and suggestion.get("Nombre"):
                suggestions.append((name, suggestion.get("Nombre") or ""))
            continue
        matched.extend(_matched(name, row) for row in found.rows)

    present = {str(m.abbreviation).strip() for m in matched if m.abbreviation}
    for name, candidates in several:
        row = covered_by(list(candidates), present)
        if row is not None:
            unmatched.remove(name)
            matched.append(_matched(name, row))
            continue
        ambiguous.append(
            (
                name,
                tuple(
                    {"abbreviation": c.get("Abrev"), "name": c.get("Nombre")} for c in candidates
                ),
            )
        )
    return PracticeMatches(
        matched=tuple(matched),
        unmatched=tuple(unmatched),
        suggestions=tuple(suggestions),
        ambiguous=tuple(ambiguous),
    )


def _matched(name: str, row: dict) -> MatchedPractice:
    return MatchedPractice(
        as_written=name,
        abbreviation=row.get("Abrev"),
        codigo=row.get("Codigo"),
        name=row.get("Nombre"),
    )


def suggest_practice(name: str, nomen_rows: list[dict]) -> dict | None:
    """The one Nomen row a typo away from `name`, or None.

    Compares `spelling_key`s (the whole name, and as many of its leading
    words as the patient wrote) with an edit distance that counts a swap of
    two letters as one. The budget is absolute, not a ratio — short names like
    GOT/GPT or T3/T4 are one letter apart and a ratio would call them close:
    no suggestion below five letters, one edit up to eight, two above. The best
    row must be strictly closer than every other, or there is nothing to ask.
    """
    key = spelling_key(name)
    if len(key) < 5:
        return None
    budget = 1 if len(key) <= 8 else 2
    best: dict | None = None
    best_distance = budget + 1
    tied = False
    words = len(key.split())
    for row in nomen_rows:
        row_key = spelling_key(row.get("Nombre"))
        # "hemogrma" is a typo of HEMOGRAMA COMPLETO's first word, not of the
        # whole name: compare against the row's leading words too.
        leading = " ".join(row_key.split()[:words])
        distance = min(_edit_distance(key, row_key, budget), _edit_distance(key, leading, budget))
        if distance < best_distance:
            best, best_distance, tied = row, distance, False
        elif distance == best_distance and distance <= budget:
            tied = True
    return None if tied else best


def _edit_distance(a: str, b: str, budget: int) -> int:
    """Optimal string alignment distance, or `budget + 1` once it exceeds it."""
    if abs(len(a) - len(b)) > budget:
        return budget + 1
    prev2: list[int] = []
    prev = list(range(len(b) + 1))
    for i in range(1, len(a) + 1):
        cur = [i] + [0] * len(b)
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        # A transposition reaches back two rows, so both must be over budget.
        if min(cur) > budget and min(prev) > budget:
            return budget + 1
        prev2, prev = prev, cur
    return min(prev[-1], budget + 1)
