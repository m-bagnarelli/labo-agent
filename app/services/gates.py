"""Pre-write gates: validate an order against LabWin's own tables before
anything is written.

The model never decides what a practice or an insurer is (AGENTS.md
principle 1). Once the coverage is settled these gates
map the *verbatim* extraction to LabWin's nomenclator — each practice → `Nomen`
abbreviation, the insurer → `ObraSoc` number, the doctor → `NumMedico` — and
report every inconsistency. A critical finding (a practice LabWin doesn't know,
an insurer without an `ObraSoc` code, a coverage that rejects photo orders)
blocks the flow when `DRY_RUN=false` (report-only otherwise, ADR 0018): the
conversation derives to a human instead of writing an order LabWin cannot
honor. Non-critical findings (unknown doctor) are
best-effort: the write proceeds with what maps.

The functions are pure — extraction + table rows in, a report out — so they are
unit-testable without LabWin. Fetching the rows is the caller's job
(`services/labwin_tables.py` via `LabWinProvider.fetch_table`); a reader returning
no rows for a tenant means the gates cannot run and the caller derives
(`GatesUnavailable`).

The output `validated_data` is what `services/intake.py` turns into the
`POST /Pacientes` payload (Mutual, practice codes, NumMedico). Administrative
lines such as Acto Bioquímico are omitted (`skipped`): they are not studies
and must not block.
"""

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache

from app.domain.order import OrderExtraction
from app.providers.knowledge import CoverageEntry, normalize
from app.services.not_offered import outside_the_lab
from app.services.order_date import parse_order_date
from app.services.practice_prices import ParticularPrice
from app.services.study_preparation import Preparation

# Studies that only mean their practices next to others in the same order
# (ADR 0091): `alias_key` → (abbreviations, any of which the order must also
# have). «TG» → TGL when the order asks for COL, HDR, HDL or LDL.
ContextAliases = dict[str, tuple[tuple[str, ...], frozenset[str]]]


class GatesUnavailable(RuntimeError):
    """The gate tables could not be read (no sede, LabWin unreachable). The
    caller derives to a human — a write must never skip validation."""


@dataclass(frozen=True)
class GateTables:
    """The three LabWin tables the gates read. Codes are identical across
    sedes (client-confirmed), so one sede's read serves the tenant."""

    nomen: list[dict]
    obrasoc: list[dict]
    medicos: list[dict]
    # Studies an operator resolved for good: `alias_key` → the abbreviations
    # of its practices, one or several (ADR 0073/0079).
    aliases: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # Remembered studies that only hold next to others in the order (ADR 0091).
    context_aliases: ContextAliases = field(default_factory=dict)
    # The laboratory's catalog: abbreviation → (weekdays, working days to the
    # result) (ADR 0074).
    timing: dict[str, tuple[tuple[int, ...], int]] = field(default_factory=dict)
    # The laboratory's particular prices: `prices_key` → price (ADR 0096).
    prices: dict[str, ParticularPrice] = field(default_factory=dict)
    # Abbreviations the laboratory does not do (ADR 0103): marked in its catalog.
    not_done: frozenset[str] = frozenset()
    # The laboratory's preparation texts: abbreviation → its preparation (ADR 0108).
    preparations: dict[str, Preparation] = field(default_factory=dict)

    def usable(self) -> bool:
        """Whether these tables can validate anything.

        An empty `Nomen` or `ObraSoc` is a failed read wearing the costume of a
        successful one: running the gates against them marks every practice
        unknown and every insurer not-found, so the patient hears "there is
        something about your order that does not add up" when the truth is that
        we could not reach the nomenclator. `Medicos` may legitimately be empty
        — an unknown doctor is a warn, never a block.
        """
        return bool(self.nomen) and bool(self.obrasoc)


@dataclass(frozen=True)
class GatesReport:
    """Outcome of one gate run: whether it blocks, the validated data the
    intake will use, and every finding (critical and warn)."""

    critical: bool
    validated_data: dict
    findings: list[dict] = field(default_factory=list)


def _norm(value: str | None) -> str:
    return normalize(value or "")


def is_administrative_practice(name: str | None, abbreviation: str | None = None) -> bool:
    """Billing / paperwork lines that print on Argentine orders but are not
    LabWin studies. Omitting them is not a Nomen miss and must not derive.

    ``abbreviation`` is accepted so callers can pass an extracted practice
    through without a second helper; matching is by name only (`AB` is too
    short to trust on its own).
    """
    del abbreviation
    tokens = "".join(ch if ch.isalnum() else " " for ch in _norm(name)).split()
    return tokens == ["acto", "bioquimico"]


# Words that say "a study of" without naming one. Dropped from both sides of a
# spelling comparison, so "análisis de orina completo" keys like "ORINA COMPLETA".
_FILLER_WORDS = frozenset(
    {
        "analisis",
        "estudio",
        "estudios",
        "examen",
        "de",
        "del",
        # Method connectors: «chagas por PCR» is CHAGAS PCR, «toxoplasmosis con
        # IgG» is TOXOPLASMOSIS IgG.
        "por",
        "con",
        "el",
        "la",
        "los",
        "las",
        "un",
        "una",
    }
)

# Short forms doctors write for a whole word, expanded before the spelling
# key: «RTO DE COLONIAS» is RECUENTO DE COLONIAS (ADR 0071).
_WORD_ABBREVIATIONS = {"rto": "recuento"}


@lru_cache(maxsize=8192)
def spelling_key(text: str | None) -> str:
    """A practice name reduced to how it sounds in Rioplatense Spanish, so the
    spellings a patient (or a doctor's hand) produces compare equal: silent h,
    b/v, c/s/z before e/i, qu/k, ll/y, doubled letters, gender and plural
    endings, filler words. "epatograma" and "HEPATOGRAMA", "glusemia" and
    "GLUCEMIA", "orina completo" and "ORINA COMPLETA" share a key.

    Words of three letters or fewer, words with digits and Roman numerals are
    kept as written: they are acronyms (HDL, LH, TSH, T3, B12) or factor
    numbers (XI, XIII), and folding them would make HDL and LDL, LH and FSH,
    or factor XI and XIII collide.
    """
    words = "".join(ch if ch.isalnum() else " " for ch in _norm(text)).split()
    words = [_WORD_ABBREVIATIONS.get(word, word) for word in words]
    keys = [_word_key(word) for word in words if word not in _FILLER_WORDS]
    return " ".join(key for key in keys if key)


# A Roman numeral, which folding would wreck: XIII → "xi" (doubled letters)
# made FACTOR XIII read as FACTOR XI.
_ROMAN_RE = re.compile(r"^m{0,3}(cm|cd|d?c{0,3})(xc|xl|l?x{0,3})(ix|iv|v?i{0,3})$")


def _word_key(word: str) -> str:
    if len(word) <= 3 or any(ch.isdigit() for ch in word) or _ROMAN_RE.match(word):
        return word
    w = word.replace("ch", "\0").replace("h", "")
    w = w.replace("qu", "k")
    w = re.sub(r"c(?=[ei])", "s", w)
    w = re.sub(r"g(?=[ei])", "j", w)
    w = w.replace("c", "k").replace("v", "b").replace("z", "s").replace("ll", "y")
    w = re.sub(r"(.)\1+", r"\1", w).replace("\0", "ch")
    if len(w) > 4 and w.endswith("s"):
        w = w[:-1]
    if len(w) > 3 and w[-1] in "aeo":
        w = w[:-1]
    return w


# At most this many rows are offered when a practice is ambiguous; the panel
# can search the whole nomenclator beyond them.
MAX_CANDIDATES = 15


@dataclass(frozen=True)
class NomenMatch:
    """What one practice resolved to (ADR 0071).

    `row` is set only for a match; `also` holds the other practices of a study
    remembered as several («UROCULTIVO» → RDC + TIP + ATB, ADR 0079).
    `candidates` is set only when several practices fit and the code must
    not choose: a person picks one.
    """

    row: dict | None
    # alias | abbreviation | name | spelling | word_order | contained | ambiguous | unknown
    how: str
    candidates: tuple[dict, ...] = ()
    also: tuple[dict, ...] = ()

    @property
    def rows(self) -> tuple[dict, ...]:
        """Every practice the study resolved to; empty unless matched."""
        return (self.row, *self.also) if self.row is not None else ()

    @property
    def status(self) -> str:
        if self.row is not None:
            return "matched"
        return "ambiguous" if self.candidates else "unknown"


def _one_practice(rows: list[dict]) -> bool:
    """Rows that are one LabWin practice: the same abbreviation, case included
    (the mock lists synonyms as rows sharing one, PLAQUETAS → HEM)."""
    return len({str(r.get("Abrev") or "") for r in rows}) == 1


def _by_abbreviation(abbreviation: str, nomen_rows: list[dict]) -> list[dict]:
    """Rows answering to an abbreviation. Case decides only between practices
    that differ in nothing else (LabWin has APB and APb); otherwise `tsh` as
    the vision or a patient writes it is TSH."""
    exact = [r for r in nomen_rows if str(r.get("Abrev") or "").strip() == abbreviation]
    if exact:
        return exact
    folded = abbreviation.casefold()
    return [r for r in nomen_rows if str(r.get("Abrev") or "").strip().casefold() == folded]


def _resolved(rows: list[dict], how: str) -> NomenMatch | None:
    if not rows:
        return None
    if _one_practice(rows):
        return NomenMatch(rows[0], how)
    return NomenMatch(None, "ambiguous", tuple(rows[:MAX_CANDIDATES]))


# Words that qualify a practice without naming another study («hepatograma
# completo», COAGULOGRAMA BASICO, INSULINA SERICA, PLAQUETAS, RECUENTO DE), as
# `spelling_key` writes them. Any other word one side has and the other lacks
# may be a second study on the line («colesterol HDL LDL» is not COLESTEROL
# HDL alone) or a more specific practice (AMILASA EN ORINA is not «amilasa»).
_QUALIFIER_KEYS = frozenset(
    {"komplet", "simpl", "rutin", "basik", "total", "serik", "plasmatik", "rekuent"}
)

_PARENS_RE = re.compile(r"\(([^)]*)\)")


@lru_cache(maxsize=8192)
def _names(nombre: str, dashes: bool = False) -> tuple[str, ...]:
    """A Nomen name and the alternatives it spells out, normalized: what is
    inside and outside parentheses («TRANSAMINASA GOT (AST)»). With `dashes`,
    also each side of a spaced dash («TSH - TIROTROFINA PLASMATICA») — only
    for the whole-word step: «HIV - RESISTENCIA A ANTIRETROVIRALES» does not
    make «HIV» its name."""
    full = _norm(nombre)
    outside = _norm(_PARENS_RE.sub(" ", nombre))
    names = [full, outside, *(_norm(inner) for inner in _PARENS_RE.findall(nombre))]
    if dashes:
        names.extend(_norm(part) for part in outside.split(" - "))
    return tuple(dict.fromkeys(n for n in names if n))


def _only_qualifiers_differ(longer: list[str], shorter: list[str]) -> bool:
    left = list(longer)
    for word in shorter:
        left.remove(word)
    return all(word in _QUALIFIER_KEYS for word in left)


def _contains(outer: list[str], inner: list[str]) -> bool:
    """Whether `inner` appears in `outer` as consecutive whole words."""
    n = len(inner)
    return 0 < n <= len(outer) and any(outer[i : i + n] == inner for i in range(len(outer) - n + 1))


_ARTICLES = frozenset({"el", "la", "los", "las", "un", "una"})


@lru_cache(maxsize=8192)
def _nomen_key(text: str | None) -> str:
    """`spelling_key` for comparing against Nomen names: an article that ends
    the name is the name, not filler — «ANTI LA» is anti-La, and keyed as
    «anti» it answered to any «anti» (ADR 0071 amendment, 2026-10-18). Only
    the matcher uses it; insurer words keep `spelling_key`, remembered
    studies `alias_key`."""
    key = spelling_key(text)
    last = "".join(ch if ch.isalnum() else " " for ch in _norm(text)).split()[-1:]
    return f"{key} {last[0]}".strip() if last and last[0] in _ARTICLES else key


@lru_cache(maxsize=8192)
def alias_key(text: str | None) -> str:
    """The key a remembered study is stored and looked up by (ADR 0079
    amendment, 2026-10-18). Like `_nomen_key`, but words of five letters or
    fewer stay as written: they are acronyms, and folding them made ASTO
    (antiestreptolisinas) answer to AST (GOT), ATTG to ATG, AcHBs to AcHBe.
    Longer words keep the spelling tolerance («urocultibo» is UROCULTIVO)."""
    words = "".join(ch if ch.isalnum() else " " for ch in _norm(text)).split()
    words = [_WORD_ABBREVIATIONS.get(word, word) for word in words]
    last = len(words) - 1
    keys = [
        word if len(word) <= 5 else _word_key(word)
        for i, word in enumerate(words)
        if word not in _FILLER_WORDS or (i == last and word in _ARTICLES)
    ]
    return " ".join(key for key in keys if key)


def _rivals(text: str, hits: list[dict], nomen_rows: list[dict]) -> list[dict]:
    """Practices other than `hits` that answer to `text` by their own whole
    name (its words, in order) or, for one word, by their abbreviation —
    the latter first, as the likeliest reading («IgE» is IGE)."""
    words = _nomen_key(text).split()
    one_word = " " not in text.strip()
    folded = text.strip().casefold()
    taken = {id(r) for r in hits}
    by_abbreviation: list[dict] = []
    by_name: list[dict] = []
    for row in nomen_rows:
        if id(row) in taken:
            continue
        if one_word and str(row.get("Abrev") or "").strip().casefold() == folded:
            by_abbreviation.append(row)
        elif words and _contains(_nomen_key(str(row.get("Nombre") or "")).split(), words):
            by_name.append(row)
    return by_abbreviation + by_name


def _guarded(
    found: NomenMatch | None, text: str, nomen_rows: list[dict], derived: bool
) -> NomenMatch | None:
    """A match through a name's derived alternative — what is inside or
    outside its parentheses, a side of its dash — stands only when no other
    practice answers to the text by its whole name or its abbreviation:
    PROLACTINA (12 O 18 hs) is not «prolactina» while PROLACTINA
    PLASMATICA-RIA exists, INMUNOGLOBULINA E (IgE) EN LAGRIMAS is not «IgE»
    while IGE is an abbreviation. The matched row's own abbreviation being
    the text settles it («BNP» is PEPTIDO NATRIURETICO(BNP), abbreviated BNP)."""
    if found is None or found.row is None or not derived:
        return found
    if str(found.row.get("Abrev") or "").strip().casefold() == text.strip().casefold():
        return found
    rivals = _rivals(text, [found.row], nomen_rows)
    if not rivals or _one_practice([found.row, *rivals]):
        return found
    candidates = (*rivals[:1], found.row, *rivals[1:])
    return NomenMatch(None, "ambiguous", candidates[:MAX_CANDIDATES])


def _weak_alternative(row: dict, alternative: list[str], full: str, words: list[str]) -> bool:
    """A short acronym that is only a parenthesis or a dash side of the name
    («ANTI FOSFOLIPIDOS TOTALES - IgA», «HAV - INHIBICION RELATIVA») and not
    the row's own abbreviation: it makes the row a candidate, never a match,
    unless the text is exactly that word. «IgA total» is not antiphospholipid
    IgA."""
    if len(alternative) != 1 or alternative == words or " ".join(alternative) == full:
        return False
    word = alternative[0]
    short = len(word) <= 4 or any(ch.isdigit() for ch in word)
    return short and word != _nomen_key(str(row.get("Abrev") or ""))


def resolve_nomen(
    name: str | None,
    abbreviation: str | None,
    nomen_rows: list[dict],
    aliases: dict[str, tuple[str, ...]] | None = None,
) -> NomenMatch:
    """One practice → one Nomen row, several candidates, or nothing.

    Ordered by determinism, each step only when the previous found nothing:

    0. A study an operator resolved for good («usar siempre esta», ADR
       0073) to one practice or several (ADR 0079), while every one of its
       abbreviations is still in Nomen.
    1. The abbreviation, when the order printed one (`_by_abbreviation`).
    2. The exact name, or one the name spells out (`_names`), accents and
       case aside.
    3. The same `spelling_key` (misspellings, gender, plural — ADR 0068),
       then the same words in another order: LabWin writes «COLONIAS
       RECUENTO DE» for «recuento de colonias».
    4. A single word that is a LabWin abbreviation is only a candidate:
       LabWin's codes are the laboratory's own («HCG» is hepatitis C genome
       here); the acronyms doctors write are remembered studies (step 0).
    5. Whole words: one practice's name and the text differ only in
       qualifiers («hepatograma completo» → HEPATOGRAMA, «cortisol» →
       CORTISOL PLASMATICO), and no other practice shares words with it.

    Several practices at any step are `ambiguous`, never a guess — and so is
    a text that only appears inside a more specific name («amilasa» in
    AMILASA EN ORINA, while AMILASEMIA is what the doctor meant): ADR 0071.
    A match through only part of a name (inside or outside its parentheses,
    a side of its dash) also has to beat the practices whose whole name or
    abbreviation answers to the text (`_guarded`), and a short acronym that
    is only such a part is a candidate, never a match (`_weak_alternative`).

    Public because the sin-orden path matches studies the patient *named*
    against the same table (`services/validators.match_practices`), and the
    two readings of "what is this study" must not drift apart.
    """
    written_key = alias_key(name) if name else ""
    remembered = (aliases or {}).get(written_key) if written_key else None
    if remembered:
        rows = [
            next((r for r in nomen_rows if str(r.get("Abrev") or "").strip() == abrev), None)
            for abrev in remembered
        ]
        if all(rows):
            return NomenMatch(rows[0], "alias", also=tuple(rows[1:]))
    abbrev = (abbreviation or "").strip()
    if abbrev:
        found = _resolved(_by_abbreviation(abbrev, nomen_rows), "abbreviation")
        if found is not None:
            return found
    text = _norm(name)
    if not text:
        return NomenMatch(None, "unknown")

    written = (name or "").strip()
    hits = [r for r in nomen_rows if text in _names(str(r.get("Nombre") or ""))]
    derived = not any(_norm(str(r.get("Nombre") or "")) == text for r in hits)
    found = _guarded(_resolved(hits, "name"), written, nomen_rows, derived)
    if found is not None:
        return found

    key = _nomen_key(text)
    if not key:
        return NomenMatch(None, "unknown")
    hits = [
        r for r in nomen_rows if key in {_nomen_key(n) for n in _names(str(r.get("Nombre") or ""))}
    ]
    derived = not any(_nomen_key(str(r.get("Nombre") or "")) == key for r in hits)
    found = _guarded(_resolved(hits, "spelling"), written, nomen_rows, derived)
    if found is not None:
        return found
    words_sorted = sorted(key.split())
    if len(words_sorted) > 1:
        hits = [
            r
            for r in nomen_rows
            if any(
                sorted(_nomen_key(n).split()) == words_sorted
                for n in _names(str(r.get("Nombre") or ""))
            )
        ]
        derived = not any(
            sorted(_nomen_key(str(r.get("Nombre") or "")).split()) == words_sorted for r in hits
        )
        found = _guarded(_resolved(hits, "word_order"), written, nomen_rows, derived)
        if found is not None:
            return found

    # A single word that is a LabWin abbreviation is a candidate, not a match
    # (ADR 0071 amendment, 2026-10-18): LabWin's codes are the laboratory's
    # own, and a doctor's acronym can be another practice's code — HCG is
    # hepatitis C genome here, gonadotropin for doctors; HAM, CLU, CBC, HPG
    # likewise. The ones doctors do write are remembered studies (step 0).
    by_code = _by_abbreviation(written, nomen_rows) if " " not in written else []

    words = key.split()
    same: list[dict] = []  # names that differ from the text only in qualifiers
    other: list[dict] = []  # names that share words with it and differ in more
    same_derived: set[int] = set()  # `same` through an alternative, not the whole name
    for row in nomen_rows:
        fits = None
        full = _nomen_key(str(row.get("Nombre") or ""))
        for alternative in _names(str(row.get("Nombre") or ""), dashes=True):
            row_words = _nomen_key(alternative).split()
            if _contains(words, row_words):
                pair = (words, row_words)
            elif _contains(row_words, words):
                pair = (row_words, words)
            else:
                continue
            fits = _only_qualifiers_differ(*pair) and not _weak_alternative(
                row, row_words, full, words
            )
            if fits:
                if " ".join(row_words) != full:
                    same_derived.add(id(row))
                break
        if fits is True:
            same.append(row)
        elif fits is False:
            other.append(row)
    by_code = [r for r in by_code if r not in same and r not in other]
    if same and not other and not by_code and _one_practice(same):
        return _guarded(
            NomenMatch(same[0], "contained"), written, nomen_rows, id(same[0]) in same_derived
        )
    if by_code or same or other:
        return NomenMatch(None, "ambiguous", tuple((by_code + same + other)[:MAX_CANDIDATES]))
    return NomenMatch(None, "unknown")


def obrasoc_from_coverage(entries: list[CoverageEntry]) -> list[dict]:
    """Synthesize ObraSoc rows from the Postgres coverage config, for a lab
    without LabWin's API (ADR 0100). The row carries the coverage's
    `obrasoc_code` as `Numero` — the exact key `match_obrasoc` matches on — its
    name as `Nombre` (so the particular-by-name lookup still works) and its
    acronym as `Sigla`, mirroring a real ObraSoc row's shape. Entries without a
    code keep an empty `Numero`: `match_obrasoc` never matches them, and
    `run_gates` with `needs_insurer_code=False` lets them through (reception
    picks the insurer by hand), but their `Nombre` stays reachable.
    """
    return [
        {"Numero": entry.obrasoc_code, "Nombre": entry.name, "Sigla": entry.acronym}
        for entry in entries
    ]


def match_obrasoc(coverage_entry: CoverageEntry, obrasoc_rows: list[dict]):
    """Coverage → ObraSoc row via the sheet's `labwin_code` (the `Numero` in
    LabWin's ObraSoc table). No code or no row = critical."""
    code = _norm(coverage_entry.obrasoc_code)
    if not code:
        return None, "missing_labwin_code"
    for row in obrasoc_rows:
        if code == _norm(row.get("Numero")):
            return row, "matched"
    return None, "not_found"


def _match_doctor(extraction: OrderExtraction, medicos_rows: list[dict]):
    """Doctor name → Medicos row (NumMedico). Best-effort: an unknown doctor is
    a warn, never a block — the POST can proceed without the code."""
    name = _norm(extraction.doctor_name)
    if not name:
        return None, "absent"
    matches = [
        row
        for row in medicos_rows
        if name == _norm(row.get("Nombre"))
        or (name and _norm(row.get("Nombre")) and _norm(row.get("Nombre")) in name)
        or (name and _norm(row.get("Nombre")) and name in _norm(row.get("Nombre")))
    ]
    if len(matches) == 1:
        return matches[0], "matched"
    if len(matches) > 1:
        return None, "ambiguous"
    return None, "not_found"


@dataclass(frozen=True)
class PracticesCheck:
    """Each extracted practice against `Nomen`: the `validated_data.practices`
    rows and their findings."""

    practices: list[dict]
    findings: list[dict]

    @property
    def critical(self) -> bool:
        return any(f["level"] == "critical" for f in self.findings)

    def unknown(self) -> list[str]:
        """The practices a person has to resolve, as written on the order:
        LabWin does not know them, or knows several that fit (ADR 0071)."""
        return [p["as_written"] for p in self.practices if p["status"] in ("unknown", "ambiguous")]

    def not_offered(self) -> list[str]:
        """What the order asks for that the laboratory does not do, by kind
        («ecografías»), once each: the line never reaches LabWin."""
        return list(
            dict.fromkeys(p["kind"] for p in self.practices if p["status"] == "not_offered")
        )


def covered_by(candidates: list[dict], present: set[str]) -> dict | None:
    """The one candidate of an ambiguous study that the same request already
    has (ADR 0079): «TIPIFICACION» under «UROCULTIVO», remembered as RDC +
    TIP + ATB, is TIP. The order chose it, not the code; with none or several
    of them present, a person still picks."""
    on = [c for c in candidates if str(c.get("Abrev") or "").strip() in present]
    return on[0] if len({str(c.get("Abrev")).strip() for c in on}) == 1 else None


def check_practices(
    practices,
    nomen_rows: list[dict],
    aliases: dict[str, tuple[str, ...]] | None = None,
    context_aliases: ContextAliases | None = None,
    not_done: frozenset[str] = frozenset(),
) -> PracticesCheck:
    """The practice half of the gates. Public because the desk runs it as soon
    as an order photo is read: a study the nomenclator does not know hands the
    request off then, before the patient is asked for anything else.

    A study can be several practices (ADR 0079): one row each, under the
    same `as_written`. An ambiguous line whose candidates the request
    already has once is that one (`covered_by`). A line still open whose
    remembered study only holds next to others (`context_aliases`, ADR 0091)
    is resolved when the order already matched one of them: «TG» next to a
    lipid profile is TGL."""
    practices_out: list[dict] = []
    open_candidates: dict[int, list[dict]] = {}
    for practice in practices:
        if is_administrative_practice(practice.name, practice.abbreviation):
            practices_out.append(
                {
                    "as_written": practice.name,
                    "abbreviation": None,
                    "codigo": None,
                    "name": None,
                    "status": "skipped",
                }
            )
            continue
        kind = outside_the_lab(practice.name)
        if kind is not None:
            # Before Nomen: «ECO» there is another practice.
            practices_out.append(
                {
                    "as_written": practice.name,
                    "abbreviation": None,
                    "codigo": None,
                    "name": None,
                    "status": "not_offered",
                    "kind": kind,
                }
            )
            continue
        found = resolve_nomen(practice.name, practice.abbreviation, nomen_rows, aliases)
        if found.row is not None:
            for row in found.rows:
                line = {
                    "as_written": practice.name,
                    "abbreviation": row.get("Abrev"),
                    "codigo": row.get("Codigo"),
                    "name": row.get("Nombre"),
                    "status": "matched",
                }
                # A line an operator resolved to several practices comes back
                # as one copy per practice: each is listed once.
                if line not in practices_out:
                    practices_out.append(line)
            continue
        out = {
            "as_written": practice.name,
            "abbreviation": practice.abbreviation,
            "codigo": None,
            "name": None,
            "status": found.status,
        }
        if found.candidates:
            out["candidates"] = [
                {"abbreviation": c.get("Abrev"), "name": c.get("Nombre")} for c in found.candidates
            ]
            open_candidates[len(practices_out)] = list(found.candidates)
        practices_out.append(out)

    present = {
        str(p["abbreviation"]).strip()
        for p in practices_out
        if p["status"] == "matched" and p.get("abbreviation")
    }
    for index, candidates in open_candidates.items():
        row = covered_by(candidates, present)
        if row is not None:
            practices_out[index] = {
                "as_written": practices_out[index]["as_written"],
                "abbreviation": row.get("Abrev"),
                "codigo": row.get("Codigo"),
                "name": row.get("Nombre"),
                "status": "matched",
            }
    if context_aliases:
        practices_out = _with_context(practices_out, present, nomen_rows, context_aliases)
    if not_done:
        practices_out = _without_not_done(practices_out, not_done)

    findings: list[dict] = [
        {
            "item": "practice",
            "level": "critical",
            "detail": (
                f"practice {p['as_written']!r} matches several Nomen practices"
                if p["status"] == "ambiguous"
                else f"practice {p['as_written']!r} not found in Nomen"
            ),
        }
        for p in practices_out
        if p["status"] in ("ambiguous", "unknown")
    ]
    if practices_out and all(p["status"] in ("skipped", "not_offered") for p in practices_out):
        findings.append(
            {
                "item": "practice",
                "level": "critical",
                "detail": "no LabWin studies left after omitting administrative lines "
                "and studies the laboratory does not do",
            }
        )
    return PracticesCheck(practices=practices_out, findings=findings)


def _without_not_done(lines: list[dict], not_done: frozenset[str]) -> list[dict]:
    """Practices the laboratory does not do (ADR 0103), however the line
    resolved: a line made only of them is `not_offered`, named as written;
    a line with others keeps the others, and a candidate list keeps the
    other candidates (a person still picks)."""

    def marked(abbreviation: object) -> bool:
        return str(abbreviation or "").strip() in not_done

    def flagged(line: dict) -> bool:
        if line["status"] == "ambiguous":
            return all(marked(c.get("abbreviation")) for c in line.get("candidates") or [{}])
        return line["status"] == "matched" and marked(line.get("abbreviation"))

    done = {
        line["as_written"] for line in lines if line["status"] == "matched" and not flagged(line)
    }
    out: list[dict] = []
    for line in lines:
        if line["status"] == "ambiguous" and not flagged(line):
            left = [c for c in line.get("candidates") or [] if not marked(c.get("abbreviation"))]
            out.append({**line, "candidates": left})
        elif not flagged(line):
            out.append(line)
        elif line["as_written"] not in done:
            gone = {
                "as_written": line["as_written"],
                "abbreviation": None,
                "codigo": None,
                "name": None,
                "status": "not_offered",
                "kind": line["as_written"],
            }
            if gone not in out:
                out.append(gone)
    return out


def _with_context(
    lines: list[dict], present: set[str], nomen_rows: list[dict], context_aliases: ContextAliases
) -> list[dict]:
    """Open lines resolved by what the rest of the order asks for (ADR 0091).
    `present` is what the order matched on its own, so one conditional study
    never unlocks another; every practice must still be in Nomen, as for any
    remembered study."""
    out: list[dict] = []
    for line in lines:
        rule = None
        if line["status"] in ("unknown", "ambiguous"):
            rule = context_aliases.get(alias_key(line["as_written"]))
        if rule is not None and rule[1] & present:
            rows = [
                next((r for r in nomen_rows if str(r.get("Abrev") or "").strip() == abrev), None)
                for abrev in rule[0]
            ]
            if all(rows):
                for row in rows:
                    resolved = {
                        "as_written": line["as_written"],
                        "abbreviation": row.get("Abrev"),
                        "codigo": row.get("Codigo"),
                        "name": row.get("Nombre"),
                        "status": "matched",
                    }
                    if resolved not in out:
                        out.append(resolved)
                continue
        out.append(line)
    return out


def _check_order_date(
    as_written: str | None, coverage_entry: CoverageEntry | None, today: date | None
) -> dict:
    """The order's date against its insurer's validity days (ADR 0104). Only
    an insurer with days is checked (none = the date does not matter, e.g.
    OSDE), and only a date read in full: a misread never turns an order away."""
    days = coverage_entry.order_validity_days if coverage_entry is not None else None
    read = parse_order_date(as_written, today) if today is not None else None
    if days is None or today is None:
        status = "not_checked"
    elif read is None:
        status = "unread"
    elif today > read + timedelta(days=days):
        status = "expired"
    else:
        status = "valid"
    return {
        "as_written": as_written,
        "date": read.isoformat() if read is not None else None,
        "valid_days": days,
        "status": status,
    }


def run_gates(
    extraction: OrderExtraction,
    coverage_entry: CoverageEntry | None,
    *,
    nomen_rows: list[dict],
    obrasoc_rows: list[dict],
    medicos_rows: list[dict],
    particular: bool = False,
    skip_doctor: bool = False,
    skip_photo_order: bool = False,
    aliases: dict[str, tuple[str, ...]] | None = None,
    context_aliases: ContextAliases | None = None,
    needs_insurer_code: bool = True,
    not_done: frozenset[str] = frozenset(),
    today: date | None = None,
) -> GatesReport:
    """Validate an interpreted order against the LabWin tables. `critical`
    means the flow must not write (or continue toward a write): the conversation
    derives to a human.

    `particular=True` skips the ObraSoc match against a coverage-sheet entry
    and looks up PARTICULAR by name instead. `skip_doctor=True` is the
    sin-orden path (ADR 0034): there is no stamp to match. `skip_photo_order`
    skips the sheet's "acepta foto" check (sin-orden and particular writes).
    `needs_insurer_code=False` is a laboratory without LabWin's API (ADR 0100):
    nothing is written, so an insurer without a LabWin code is no finding.
    `today` (the laboratory's calendar day) turns on the order's validity
    check (ADR 0104).
    """
    checked = check_practices(extraction.practices, nomen_rows, aliases, context_aliases, not_done)
    practices_out = checked.practices
    findings: list[dict] = list(checked.findings)
    critical = checked.critical

    if particular:
        mutual = None
        insurer_status = "particular"
        for row in obrasoc_rows:
            if _norm(row.get("Nombre")) in {"particular", "particulares"}:
                mutual = row
                insurer_status = "matched"
                break
        mutual_out = {
            "obrasoc_numero": mutual.get("Numero") if mutual is not None else None,
            "name": mutual.get("Nombre") if mutual is not None else "PARTICULAR",
            "labwin_code": None,
            "status": insurer_status,
        }
    elif coverage_entry is None:
        critical = True
        findings.append(
            {
                "item": "insurer",
                "level": "critical",
                "detail": "no coverage entry to match against ObraSoc",
            }
        )
        mutual_out = {
            "obrasoc_numero": None,
            "name": None,
            "labwin_code": None,
            "status": "missing",
        }
    else:
        mutual, insurer_status = match_obrasoc(coverage_entry, obrasoc_rows)
        # The code is the ObraSoc number a write sends; without the API there
        # is no write, and reception picks the insurer in LabWin by hand.
        code_waived = insurer_status == "missing_labwin_code" and not needs_insurer_code
        if code_waived:
            pass
        elif insurer_status == "missing_labwin_code":
            critical = True
            findings.append(
                {
                    "item": "insurer",
                    "level": "critical",
                    "detail": (
                        f"{coverage_entry.name} has no labwin_code "
                        "(sheet Código LabWin and Código Mutual are empty)"
                    ),
                }
            )
        elif insurer_status == "not_found":
            critical = True
            findings.append(
                {
                    "item": "insurer",
                    "level": "critical",
                    "detail": f"labwin_code {coverage_entry.obrasoc_code} not found in ObraSoc",
                }
            )
        mutual_out = {
            "obrasoc_numero": mutual.get("Numero") if mutual is not None else None,
            "name": mutual.get("Nombre")
            if mutual is not None
            else (coverage_entry.name if code_waived else None),
            "labwin_code": coverage_entry.obrasoc_code,
            "status": insurer_status,
        }

        if not skip_photo_order and not coverage_entry.accepts_photo_order:
            critical = True
            findings.append(
                {
                    "item": "photo_order",
                    "level": "critical",
                    "detail": f"{coverage_entry.name} does not accept photo orders",
                }
            )

    order_date = _check_order_date(
        extraction.order_date, None if particular else coverage_entry, today
    )
    if order_date["status"] == "expired":
        critical = True
        findings.append(
            {
                "item": "order_date",
                "level": "critical",
                "detail": (
                    f"order dated {order_date['date']} is past "
                    f"{coverage_entry.name}'s {order_date['valid_days']} days"
                ),
            }
        )

    if skip_doctor:
        doctor = None
        doctor_status = "skipped"
    else:
        doctor, doctor_status = _match_doctor(extraction, medicos_rows)
        if doctor_status == "not_found":
            findings.append(
                {
                    "item": "doctor",
                    "level": "warn",
                    "detail": f"doctor {extraction.doctor_name!r} not found in Medicos",
                }
            )
        elif doctor_status == "ambiguous":
            findings.append(
                {
                    "item": "doctor",
                    "level": "warn",
                    "detail": f"doctor {extraction.doctor_name!r} matches several Medicos rows",
                }
            )

    photo_accepted = True
    if coverage_entry is not None and not skip_photo_order and not particular:
        photo_accepted = coverage_entry.accepts_photo_order

    validated_data = {
        "mutual": mutual_out,
        "practices": practices_out,
        "doctor": {
            "name": None if skip_doctor else extraction.doctor_name,
            "num_medico": doctor.get("Numero") if doctor is not None else None,
            "status": doctor_status,
        },
        "photo_order_accepted": photo_accepted,
        "order_date": order_date,
        "particular": particular,
        "report": findings,
    }
    return GatesReport(critical=critical, validated_data=validated_data, findings=findings)
