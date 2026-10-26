"""The laboratory's practice catalog (ADR 0071): LabWin's own nomenclator
export, kept per tenant in Postgres.

LabWin's API gives the bot each practice's abbreviation and name (`Nomen`),
but not which weekdays the laboratory does it or how long its result takes.
Those come from the «Listado de Nomenclador base» LabWin exports, imported
from the panel. Outside production, while the tenant's LabWin is the mock,
the catalog is also the Nomen the bot matches against (`as_nomen_row`).

Parsing is deterministic and keeps cells as written: abbreviations keep their
case (LabWin has APB and APb), names their spelling. Only the export's
«Sección» is read, and only to leave out what the laboratory marked
«NO USAR»; it is not stored.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from pydantic import BaseModel, Field, field_validator

from app.providers.knowledge import RowIssue, SheetFormatError, find_header, map_headers, normalize

# LabWin's weekday codes, Monday first; the index is the stored weekday.
WEEKDAY_CODES: tuple[str, ...] = ("Lu", "Ma", "Mi", "Ju", "Vi", "Sa", "Do")

PRACTICE_HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "abrev": ("abreviacion", "abreviatura", "abrev", "abrev."),
    "nombre": ("denominacion", "nombre", "practica", "nombre del analisis"),
    "realization_days": ("dias de realizacion", "dias realizacion", "dias"),
    "turnaround_days": ("dias para finalizacion", "dias finalizacion", "demora"),
    "section": ("seccion",),
}

# A «Sección» naming one of these marks practices the laboratory retired.
_RETIRED_SECTIONS = ("no usar",)


class PracticeEntry(BaseModel):
    abrev: str = Field(min_length=1, max_length=32)
    nombre: str = Field(min_length=1, max_length=255)
    realization_days: list[int] = Field(default_factory=list)
    turnaround_days: int = Field(default=0, ge=0, le=365)
    # The laboratory does not do it (ADR 0103). LabWin's export has no such
    # column: set in the panel, kept across imports.
    not_done: bool = False

    @field_validator("abrev", "nombre")
    @classmethod
    def _trim(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("empty")
        return value

    @field_validator("realization_days")
    @classmethod
    def _weekdays(cls, value: list[int]) -> list[int]:
        if any(day not in range(7) for day in value):
            raise ValueError("weekdays are 0..6")
        return sorted(set(value))


def parse_days(raw: str) -> list[int] | None:
    """`Lu,Ma,Mi` → [0, 1, 2]. Empty is no days; an unknown code is None."""
    days: set[int] = set()
    for part in raw.replace(";", ",").split(","):
        code = part.strip()
        if not code:
            continue
        folded = normalize(code)[:2]
        index = next((i for i, c in enumerate(WEEKDAY_CODES) if normalize(c) == folded), None)
        if index is None:
            return None
        days.add(index)
    return sorted(days)


def format_days(days: list[int]) -> str:
    return ",".join(WEEKDAY_CODES[d] for d in sorted(days))


def as_nomen_row(entry: PracticeEntry) -> dict[str, str]:
    """The catalog row as LabWin's `Nomen` answers it (every value a string).
    The export has no code or price."""
    return {
        "Abrev": entry.abrev,
        "Nombre": entry.nombre,
        "Codigo": "",
        "Precio": "",
        "Unidades": "",
        "Metodo": "",
    }


@dataclass
class ParsedPractices:
    entries: list[PracticeEntry]
    header_row: int  # 0-based index in the file
    retired: int  # rows left out for a «NO USAR» section
    issues: list[RowIssue] = field(default_factory=list)


def parse_practice_rows(rows: list[list[str]]) -> ParsedPractices:
    """Rows of the export → practices. Raises `SheetFormatError` without an
    abbreviation and a name column. A row whose days or turnaround cannot be
    read keeps the practice with that value empty, and is reported."""
    header_index = find_header(rows, PRACTICE_HEADER_ALIASES, "abrev")
    mapping, missing = map_headers(rows[header_index], PRACTICE_HEADER_ALIASES, "abrev")
    if "nombre" in missing:
        raise SheetFormatError("no name column")

    def cell(row: list[str], name: str) -> str:
        index = mapping.get(name)
        return row[index].strip() if index is not None and index < len(row) else ""

    entries: list[PracticeEntry] = []
    issues: list[RowIssue] = []
    retired = 0
    for offset, row in enumerate(rows[header_index + 1 :], start=header_index + 2):
        abrev, nombre = cell(row, "abrev"), cell(row, "nombre")
        if not abrev and not nombre:
            continue
        if any(s in normalize(cell(row, "section")) for s in _RETIRED_SECTIONS):
            retired += 1
            continue
        if not abrev or not nombre:
            issues.append(RowIssue(offset, nombre or abrev, "Falta la abreviatura o el nombre."))
            continue
        days = parse_days(cell(row, "realization_days"))
        if days is None:
            issues.append(RowIssue(offset, nombre, "No se entienden los días de realización."))
            days = []
        raw_turnaround = cell(row, "turnaround_days")
        turnaround = int(raw_turnaround) if raw_turnaround.isdigit() else 0
        if raw_turnaround and not raw_turnaround.isdigit():
            issues.append(RowIssue(offset, nombre, "Los días para finalización no son un número."))
        try:
            entries.append(
                PracticeEntry(
                    abrev=abrev,
                    nombre=nombre,
                    realization_days=days,
                    turnaround_days=min(turnaround, 365),
                )
            )
        except ValueError:
            issues.append(RowIssue(offset, nombre, "Abreviatura o nombre demasiado largos."))
    return ParsedPractices(entries=entries, header_row=header_index, retired=retired, issues=issues)


def duplicate_abbreviations(entries: list[PracticeEntry]) -> list[str]:
    """Abbreviations listed twice, exactly as written (APB and APb are two)."""
    seen: set[str] = set()
    duplicates: list[str] = []
    for entry in entries:
        if entry.abrev in seen and entry.abrev not in duplicates:
            duplicates.append(entry.abrev)
        seen.add(entry.abrev)
    return duplicates


@dataclass(frozen=True)
class CatalogDiff:
    added: list[str]  # abbreviations
    changed: list[str]
    removed: list[str]
    unchanged: int


def diff(current: list[PracticeEntry], incoming: list[PracticeEntry]) -> CatalogDiff:
    """What replacing `current` with `incoming` does, by abbreviation."""
    before = {e.abrev: e for e in current}
    after = {e.abrev: e for e in incoming}
    added = [a for a in after if a not in before]
    removed = [a for a in before if a not in after]
    # `not_done` is the panel's, not the file's: an import keeps it.
    changed = [
        a
        for a in after
        if a in before
        and after[a].model_dump(exclude={"not_done"}) != before[a].model_dump(exclude={"not_done"})
    ]
    return CatalogDiff(
        added=added,
        changed=changed,
        removed=removed,
        unchanged=len(after) - len(added) - len(changed),
    )
