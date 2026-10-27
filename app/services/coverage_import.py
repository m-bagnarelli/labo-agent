"""Coverage import and export for the panel (ADR 0067).

An import is deterministic: the file (xlsx, csv or a Google Sheet tab) is read
into rows, parsed by the same `parse_coverage_rows` the bot's sheet read uses,
and combined with the current list:

- `replace`: the file is the whole list, in the file's order; insurers
  missing from it are removed.
- `merge`: the file adds and updates; nothing is removed and the current
  order stays, new insurers going last in the file's order.

Either way a column the file does not have keeps each insurer's current value:
a sheet without «Código LabWin» must not wipe every code. Cells are never
rewritten (AGENTS.md principle 4); only outer whitespace is trimmed.

Export writes the same headers the parser reads, so a downloaded file edited
in Excel imports back unchanged.
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime
from typing import Literal

from openpyxl import Workbook, load_workbook

from app.providers.knowledge import (
    COVERAGE_HEADER_ALIASES,
    CoverageEntry,
    SheetFormatError,
    find_header,
    normalize,
)

ImportMode = Literal["replace", "merge"]
FileFormat = Literal["xlsx", "csv"]

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_ROWS = 5000
_BLANK_ROWS_STOP = 200

# Export headers and order: the lab's own sheet (each header is an alias the
# parser accepts, COVERAGE_HEADER_ALIASES), so an export imports back as is.
EXPORT_COLUMNS: tuple[tuple[str, str], ...] = (
    ("mutual_code", "Código Mutual"),
    ("labwin_code", "Código LabWin"),
    ("name", "Nombre"),
    ("acronym", "Sigla"),
    ("conditions_text", "Condiciones de atención"),
    ("requires_authorization", "Requiere autorización"),
    ("order_validity_days", "Vencimiento de la orden en días"),
    ("accepts_photo_order", "Acepta la orden por foto"),
    ("patient_notice", "Aviso al paciente"),
)


class ImportFileError(ValueError):
    """The upload cannot be read as a table (panel copy, Spanish)."""


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Sí" if value else "No"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))  # Excel stores 69 as 69.0
    if isinstance(value, datetime | date):
        return value.isoformat()
    return str(value)


def _check_rows(rows: list[list[str]]) -> list[list[str]]:
    if len(rows) > MAX_ROWS:
        raise ImportFileError(f"El archivo tiene más de {MAX_ROWS} filas.")
    return rows


def read_xlsx(
    data: bytes,
    aliases: dict[str, tuple[str, ...]] = COVERAGE_HEADER_ALIASES,
    key: str = "name",
    missing: str = "Ninguna hoja del Excel tiene una columna «Obra social» (o «Nombre») "
    "en sus primeras filas.",
) -> tuple[list[list[str]], str]:
    """Rows of the first tab whose header names the `key` column, and its
    name. The practice catalog import reuses it with its own headers."""
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as exc:  # openpyxl raises many types for a bad file
        raise ImportFileError("No se pudo abrir el archivo como Excel (.xlsx).") from exc
    try:
        for sheet in workbook.worksheets:
            rows: list[list[str]] = []
            blank_run = 0
            for row in sheet.iter_rows(values_only=True):
                cells = [_cell_text(value) for value in row]
                # Formatted-but-empty rows can run to the sheet's last row.
                blank_run = blank_run + 1 if not any(c.strip() for c in cells) else 0
                if blank_run > _BLANK_ROWS_STOP:
                    break
                rows.append(cells)
                if len(rows) > MAX_ROWS:
                    break
            while rows and not any(c.strip() for c in rows[-1]):
                rows.pop()
            try:
                find_header(rows, aliases, key)
            except SheetFormatError:
                continue
            return _check_rows(rows), sheet.title
    finally:
        workbook.close()
    raise ImportFileError(missing)


def read_csv(data: bytes) -> list[list[str]]:
    """CSV as Excel saves it: UTF-8 (with or without BOM) or Windows-1252,
    comma, semicolon or tab separated."""
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ImportFileError("No se pudo leer el CSV (codificación desconocida).")
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    return _check_rows(list(csv.reader(io.StringIO(text), dialect)))


def combine(
    current: list[CoverageEntry],
    incoming: list[CoverageEntry],
    present_fields: set[str],
    mode: ImportMode,
) -> list[CoverageEntry]:
    """The list after the import (see module docstring)."""
    by_key = {normalize(e.name): e for e in current}
    result: dict[str, CoverageEntry] = {} if mode == "replace" else dict(by_key)
    for entry in incoming:
        key = normalize(entry.name)
        previous = by_key.get(key)
        if previous is not None:
            kept = {
                name: getattr(previous, name)
                for name in CoverageEntry.model_fields
                if name not in present_fields
            }
            entry = entry.model_copy(update=kept)
        result[key] = entry
    return list(result.values())


def script_present_fields(entries: list[CoverageEntry], rows: list[dict] | None) -> set[str]:
    """What `scripts.import_coverage` may overwrite (ADR 0106): a JSON file's
    keys, or for a sheet every column but the panel-only charges, and the
    notice only when some row brings one. The rest keeps the row's value."""
    if rows is not None:
        return {key for row in rows for key in row if key in CoverageEntry.model_fields}
    present = set(COVERAGE_HEADER_ALIASES)
    if not any(entry.patient_notice for entry in entries):
        present.discard("patient_notice")
    return present


def duplicate_names(entries: list[CoverageEntry]) -> list[str]:
    seen: set[str] = set()
    duplicates: list[str] = []
    for entry in entries:
        key = normalize(entry.name)
        if key in seen:
            duplicates.append(entry.name)
        seen.add(key)
    return duplicates


def export_xlsx(entries: list[CoverageEntry]) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Obras sociales"
    sheet.append([header for _, header in EXPORT_COLUMNS])
    for entry in entries:
        row = []
        for name, _ in EXPORT_COLUMNS:
            value = getattr(entry, name)
            if isinstance(value, bool):
                value = "Sí" if value else "No"
            row.append("" if value is None else value)
        sheet.append(row)
        for cell in sheet[sheet.max_row]:
            # A cell starting with "=" would be written as a formula.
            if isinstance(cell.value, str) and cell.value.startswith("="):
                cell.data_type = "s"
    for column, width in zip("ABCDEFGHI", (12, 12, 40, 14, 70, 12, 12, 12, 40), strict=True):
        sheet.column_dimensions[column].width = width
    sheet.freeze_panes = "A2"
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
