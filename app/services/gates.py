"""Pre-write gates (F3.2): validate an interpreted order against LabWin's own
tables before anything is written.

The LLM proposes, the code disposes. Once the coverage is settled these gates
map the *verbatim* extraction to LabWin's nomenclator — each practice → `Nomen`
abbreviation, the insurer → `ObraSoc` number, the doctor → `NumMedico` — and
report every inconsistency. A critical finding (a practice LabWin doesn't know,
an insurer without an `ObraSoc` code, a coverage that rejects photo orders)
blocks the flow: the conversation derives to a human instead of writing an
order LabWin cannot honor. Non-critical findings (unknown doctor) are
best-effort: the write proceeds with what maps.

The functions are pure — extraction + table rows in, a report out — so they are
unit-testable without LabWin. Fetching the rows is the caller's job
(`services/inbound.py` via `LabWinProvider.fetch_table`); a reader returning
no rows for a tenant means the gates cannot run and the caller derives
(`GatesUnavailable`).

The output `validated_data` is what the F3.5 intake turns into the
`POST /Pacientes` payload (Mutual, practice codes, NumMedico). Administrative
lines such as Acto Bioquímico are omitted (`skipped`): they are not studies
and must not block.
"""

import re
from dataclasses import dataclass, field
from functools import lru_cache

from app.domain.order import OrderExtraction
from app.providers.knowledge import CoverageEntry, normalize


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
        "el",
        "la",
        "los",
        "las",
        "un",
        "una",
    }
)


@lru_cache(maxsize=8192)
def spelling_key(text: str | None) -> str:
    """A practice name reduced to how it sounds in Rioplatense Spanish, so the
    spellings a patient (or a doctor's hand) produces compare equal: silent h,
    b/v, c/s/z before e/i, qu/k, ll/y, doubled letters, gender and plural
    endings, filler words. "epatograma" and "HEPATOGRAMA", "glusemia" and
    "GLUCEMIA", "orina completo" and "ORINA COMPLETA" share a key.

    Words of three letters or fewer and words with digits are kept as written:
    they are acronyms (HDL, LH, TSH, T3, B12), and folding them would make HDL
    and LDL, or LH and FSH, collide.
    """
    words = "".join(ch if ch.isalnum() else " " for ch in _norm(text)).split()
    keys = [_word_key(word) for word in words if word not in _FILLER_WORDS]
    return " ".join(key for key in keys if key)


def _word_key(word: str) -> str:
    if len(word) <= 3 or any(ch.isdigit() for ch in word):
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


def match_nomen(
    name: str | None, abbreviation: str | None, nomen_rows: list[dict]
) -> tuple[dict | None, str]:
    """One practice → one Nomen row. Ordered by determinism: exact abbreviation,
    exact name, a unique row with the same `spelling_key` (misspellings, gender,
    plural — ADR 0068), then a unique one-way substring on the name. Anything
    ambiguous is unknown — never guess which code the patient meant.

    Public because the sin-orden path matches studies the patient *named*
    against the same table (`services/validators.match_practices`), and the
    two readings of "what is this study" must not drift apart.
    """
    abbrev = _norm(abbreviation)
    name = _norm(name)
    for row in nomen_rows:
        if abbrev and abbrev == _norm(row.get("Abrev")):
            return row, "abbreviation"
    if not name:
        return None, "unknown"

    # Exact name wins outright. It used to be collected into the same list as
    # the substring hits, so a practice whose name matched one row exactly and
    # overlapped two others came back ambiguous — "COLESTEROL TOTAL / LDL / HDL
    # / TRIGLICERIDOS" hit its own row plus COLESTEROL TOTAL plus TRIGLICERIDOS
    # and resolved to nothing. The docstring always described this order; the
    # code did not implement it.
    for row in nomen_rows:
        if name == _norm(row.get("Nombre")):
            return row, "name"

    key = spelling_key(name)
    if key:
        by_key = [row for row in nomen_rows if spelling_key(row.get("Nombre")) == key]
        if len(by_key) == 1:
            return by_key[0], "spelling"

    by_substring = [
        row
        for row in nomen_rows
        if _norm(row.get("Nombre"))
        and (name in _norm(row.get("Nombre")) or _norm(row.get("Nombre")) in name)
    ]
    if len(by_substring) == 1:
        return by_substring[0], "name"
    return None, "unknown"


def _match_nomen(practice, nomen_rows: list[dict]) -> tuple[dict | None, str]:
    """`match_nomen` for an extracted practice."""
    return match_nomen(practice.name, practice.abbreviation, nomen_rows)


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
        """The practices LabWin does not know, as written on the order."""
        return [p["as_written"] for p in self.practices if p["status"] == "unknown"]


def check_practices(practices, nomen_rows: list[dict]) -> PracticesCheck:
    """The practice half of the gates. Public because the desk runs it as soon
    as an order photo is read: a study the nomenclator does not know hands the
    request off then, before the patient is asked for anything else."""
    practices_out: list[dict] = []
    findings: list[dict] = []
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
        row, _how = _match_nomen(practice, nomen_rows)
        if row is not None:
            practices_out.append(
                {
                    "as_written": practice.name,
                    "abbreviation": row.get("Abrev"),
                    "codigo": row.get("Codigo"),
                    "name": row.get("Nombre"),
                    "status": "matched",
                }
            )
            continue
        practices_out.append(
            {
                "as_written": practice.name,
                "abbreviation": practice.abbreviation,
                "codigo": None,
                "name": None,
                "status": "unknown",
            }
        )
        findings.append(
            {
                "item": "practice",
                "level": "critical",
                "detail": f"practice {practice.name!r} not found in Nomen",
            }
        )

    if practices_out and all(p["status"] == "skipped" for p in practices_out):
        findings.append(
            {
                "item": "practice",
                "level": "critical",
                "detail": "no LabWin studies left after omitting administrative lines",
            }
        )
    return PracticesCheck(practices=practices_out, findings=findings)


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
) -> GatesReport:
    """Validate an interpreted order against the LabWin tables. `critical`
    means the flow must not write (or continue toward a write): the conversation
    derives to a human.

    `particular=True` skips the ObraSoc match against a coverage-sheet entry
    and looks up PARTICULAR by name instead. `skip_doctor=True` is the
    sin-orden path (ADR 0034): there is no stamp to match. `skip_photo_order`
    skips the sheet's "acepta foto" check (sin-orden and particular writes).
    """
    checked = check_practices(extraction.practices, nomen_rows)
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
        if insurer_status == "missing_labwin_code":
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
            "name": mutual.get("Nombre") if mutual is not None else None,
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
        "particular": particular,
        "report": findings,
    }
    return GatesReport(critical=critical, validated_data=validated_data, findings=findings)
