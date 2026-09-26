"""KnowledgeProvider: coverage and studies knowledge bases on Google Sheets.

Two client-maintained spreadsheets (docs/architecture.md):
- Coverage: one row per insurer. The attention-conditions column is curated
  text pre-formatted for WhatsApp — it is quoted verbatim by the service,
  never rewritten by the LLM (AGENTS.md principle 4).
- Studies: `{labwin_abbreviation, alternative_names, preanalytic_requirements,
  required_data}`. Mock data in the final format until the client migrates
  from AsisteClick (assumption #3).

Reads go straight to the Sheets REST API through httpx, authenticated with a
self-signed service-account JWT (google-auth signs it locally; no token
exchange, no google-api-python-client). An in-memory TTL cache (~5 min)
absorbs traffic; when the cache is expired AND Sheets is unreachable the
provider raises KnowledgeUnavailable — stale coverage data is never served
and coverage is never invented; the service derives to a human instead.
"""

import csv
import re
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import structlog
from pydantic import BaseModel

log = structlog.get_logger(__name__)

SHEETS_BASE_URL = "https://sheets.googleapis.com/v4/spreadsheets"
SHEETS_AUDIENCE = "https://sheets.googleapis.com/"
# First visible sheet tab, all reasonable columns.
DEFAULT_RANGE = "A:Z"

# Tolerant header matching: the client maintains the sheet by hand, so accept
# the natural Spanish spellings. Keys are canonical field names; values are
# accepted (normalized) header aliases.
COVERAGE_HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "name": ("nombre", "obra social", "obra social / prepaga", "os"),
    "acronym": ("sigla", "siglas", "abreviatura"),
    "conditions_text": ("condiciones", "condiciones de atencion", "condiciones de cobertura"),
    # "aututorizacion" is a live typo in the client's sheet; tolerate it.
    "requires_authorization": ("requiere autorizacion", "autorizacion", "requiere aututorizacion"),
    "order_validity_days": (
        "vigencia",
        "vigencia (dias)",
        "vigencia orden (dias)",
        "validez orden",
        "vencimiento de la orden en dias",
    ),
    "accepts_photo_order": (
        "acepta foto",
        "acepta orden por foto",
        "orden por foto",
        "acepta la orden por foto",
    ),
    # Already maintained in the client's sheet; F2's coverage ↔ ObraSoc
    # cross-reference builds on it (assumption #4).
    "labwin_code": ("codigo labwin",),
    # The sheet fills this column and leaves `Código LabWin` blank. Used as
    # the labwin_code fallback in `_parse_coverage` (ADR 0023) — not an
    # alias of `labwin_code`, or the empty LabWin column would win.
    "mutual_code": ("codigo mutual",),
}

STUDIES_HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "labwin_abbreviation": ("labwin_abbreviation", "abreviatura labwin", "codigo labwin"),
    "alternative_names": ("alternative_names", "nombres alternativos", "sinonimos"),
    "preanalytic_requirements": (
        "preanalytic_requirements",
        "requisitos preanaliticos",
        "preparacion",
    ),
    "required_data": ("required_data", "datos requeridos"),
    "fasting_hours": ("fasting_hours", "ayuno (horas)", "horas de ayuno", "ayuno"),
}

_TRUTHY = {"si", "sí", "true", "x", "1", "yes"}
_FALSY = {"no", "false", "0", "-", "n"}


class KnowledgeUnavailable(RuntimeError):
    """Sheets is unreachable and the cache is expired. The caller must not
    guess: coverage questions get a human handoff."""


class SheetFormatError(KnowledgeUnavailable):
    """The rows carry no recognizable header for the sheet's key column."""


class SheetAccessError(KnowledgeUnavailable):
    """Google refused the sheet: not shared with the service account (403)
    or no such spreadsheet (404)."""

    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code


class CoverageEntry(BaseModel):
    name: str
    acronym: str = ""
    conditions_text: str = ""  # curated, quoted verbatim to the patient
    requires_authorization: bool = False
    order_validity_days: int | None = None
    accepts_photo_order: bool = True
    labwin_code: str = ""  # LabWin ObraSoc code, used from F2 onward


class StudyEntry(BaseModel):
    labwin_abbreviation: str
    alternative_names: list[str] = []
    # Fasting is a number, not prose, because an order mixes studies and the
    # patient needs the strictest one — "no requiere ayuno" next to "ayuno de
    # 12 horas" is a sentence a patient can act on wrongly. None means the
    # sheet says nothing; 0 means it says explicitly that none is needed.
    fasting_hours: int | None = None
    preanalytic_requirements: str = ""  # everything that is not fasting
    required_data: str = ""


def normalize(text: str) -> str:
    """Accent-insensitive, case-insensitive, trimmed — used for header
    matching and insurer lookup."""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(stripped.lower().split())


def _parse_bool(raw: str) -> bool:
    return normalize(raw) in _TRUTHY


def _parse_optional_int(raw: str) -> int | None:
    """A blank cell is "the sheet does not say", which is not the same as zero."""
    text = normalize(raw)
    if not text:
        return None
    digits = "".join(c for c in text if c.isdigit())
    return int(digits) if digits else None


def _parse_optional_bool(raw: str) -> bool | None:
    """Three-valued read of a hand-maintained yes/no cell: True, False, or
    None for "not stated".

    The distinction is what keeps a spreadsheet omission from becoming an
    outage. `accepts_photo_order` defaults to True on the model, but a plain
    `_parse_bool` turns a missing column — or a blank cell — into False, which
    the F3.2 gates treat as "this coverage rejects photo orders" and derive
    *every* order to a human. Only an explicit negative may say no; silence
    means the sheet does not restrict this insurer.
    """
    value = normalize(raw)
    if value in _TRUTHY:
        return True
    if value in _FALSY:
        return False
    return None


# A hand-kept sheet often has a title or notes above the header row.
HEADER_SCAN_ROWS = 10


def find_header(rows: list[list[str]], aliases: dict[str, tuple[str, ...]], key: str) -> int:
    """Index of the first row (among the first few) naming the key column."""
    names = aliases[key]
    for index, row in enumerate(rows[:HEADER_SCAN_ROWS]):
        if any(normalize(cell) in names for cell in row):
            return index
    raise SheetFormatError(f"no header row with a {key} column in the first {HEADER_SCAN_ROWS}")


def map_headers(
    header_row: list[str], aliases: dict[str, tuple[str, ...]], key: str
) -> tuple[dict[str, int], set[str]]:
    """Resolve canonical field -> column index, plus the fields not found. A
    missing key column fails loudly rather than producing empty knowledge."""
    normalized = [normalize(cell) for cell in header_row]
    mapping: dict[str, int] = {}
    for name, candidates in aliases.items():
        for candidate in candidates:
            if candidate in normalized:
                mapping[name] = normalized.index(candidate)
                break
    missing = set(aliases) - set(mapping)
    if key in missing:
        raise SheetFormatError(f"sheet is missing its key column: {header_row}")
    return mapping, missing


@dataclass
class RowIssue:
    row: int  # 1-based, as the spreadsheet shows it
    name: str
    message: str  # panel copy, Spanish


@dataclass
class ParsedCoverage:
    """A coverage sheet read with the tolerant headers. `present_fields` are
    the `CoverageEntry` fields the file has a column for: an import keeps the
    current value of every other field."""

    entries: list[CoverageEntry]
    header_row: int  # 1-based
    missing_columns: set[str]
    present_fields: set[str]
    issues: list[RowIssue] = field(default_factory=list)


def parse_coverage_rows(rows: list[list[str]]) -> ParsedCoverage:
    """The one coverage parser: the bot's sheet read (bridge), the panel
    import and the migration script all go through it (ADR 0067)."""
    if not rows:
        return ParsedCoverage([], 0, set(COVERAGE_HEADER_ALIASES), {"name"})
    header = find_header(rows, COVERAGE_HEADER_ALIASES, "name")
    columns, missing = map_headers(rows[header], COVERAGE_HEADER_ALIASES, "name")
    present = {f for f in columns if f in CoverageEntry.model_fields}
    if "mutual_code" in columns:
        present.add("labwin_code")
    entries: list[CoverageEntry] = []
    issues: list[RowIssue] = []
    for offset, row in enumerate(rows[header + 1 :], start=header + 2):
        name = _cell(row, columns.get("name"))
        if not name:
            if any(cell.strip() for cell in row):
                issues.append(RowIssue(offset, "", "Fila sin nombre de obra social: se ignora."))
            continue
        validity_raw = _cell(row, columns.get("order_validity_days"))
        if validity_raw and not validity_raw.isdigit():
            issues.append(
                RowIssue(
                    offset, name, f"Vigencia «{validity_raw}» no es un número: queda sin dato."
                )
            )
        auth_raw = _cell(row, columns.get("requires_authorization"))
        if auth_raw and normalize(auth_raw) not in _TRUTHY | _FALSY:
            issues.append(
                RowIssue(
                    offset, name, f"Autorización «{auth_raw}» no se entiende: se toma como No."
                )
            )
        # Prefer the column named for LabWin; fall back to Código Mutual,
        # which is the one the client actually filled (ADR 0023).
        labwin_code = _cell(row, columns.get("labwin_code")) or _cell(
            row, columns.get("mutual_code")
        )
        fields = {
            "name": name,
            "acronym": _cell(row, columns.get("acronym")),
            "conditions_text": _cell(row, columns.get("conditions_text")),
            "requires_authorization": _parse_bool(auth_raw),
            "order_validity_days": int(validity_raw) if validity_raw.isdigit() else None,
            "labwin_code": labwin_code,
        }
        # Only stated when the cell says so: an unstated value must fall
        # back to the model's default (True) rather than block the order.
        photo_raw = _cell(row, columns.get("accepts_photo_order"))
        accepts_photo = _parse_optional_bool(photo_raw)
        if accepts_photo is not None:
            fields["accepts_photo_order"] = accepts_photo
        elif photo_raw:
            issues.append(
                RowIssue(offset, name, f"Foto «{photo_raw}» no se entiende: se toma como Sí.")
            )
        entries.append(CoverageEntry(**fields))
    return ParsedCoverage(entries, header + 1, missing, present, issues)


_SHEET_ID_RE = re.compile(r"/spreadsheets/d/([A-Za-z0-9_-]+)")
_GID_RE = re.compile(r"[#&?]gid=(\d+)")


def parse_sheet_url(url: str) -> tuple[str, int | None]:
    """Spreadsheet id and tab id (`gid`) from a Google Sheets link."""
    match = _SHEET_ID_RE.search(url)
    if match is None:
        raise ValueError("not a Google Sheets link")
    gid = _GID_RE.search(url)
    return match.group(1), int(gid.group(1)) if gid else None


def _cell(row: list[str], index: int | None) -> str:
    if index is None or index >= len(row):
        return ""
    return row[index].strip()


class KnowledgeProvider:
    """Read-only gateway to the coverage and studies sheets with a TTL cache."""

    def __init__(
        self,
        service_account_info: dict | None,
        coverage_sheet_id: str,
        studies_sheet_id: str,
        studies_file_path: Path | None = None,
        ttl_seconds: int = 300,
        client: httpx.AsyncClient | None = None,
        token_provider=None,
        clock=time.monotonic,
    ):
        self._info = service_account_info
        self._coverage_sheet_id = coverage_sheet_id
        self._studies_sheet_id = studies_sheet_id
        self._studies_file_path = studies_file_path
        self._ttl = ttl_seconds
        self._client = client
        self._token_provider = token_provider or self._service_account_token
        self._clock = clock
        self._credentials = None
        # sheet key -> (fetched_at, parsed rows)
        self._cache: dict[str, tuple[float, list]] = {}

    # -- public API ---------------------------------------------------------

    async def list_insurers(self) -> list[str]:
        """Names of every insurer in the coverage sheet (for the LLM prompt)."""
        return [entry.name for entry in await self._coverage_entries()]

    async def list_coverage(self) -> list[CoverageEntry]:
        """Full coverage entries, for deterministic matching (services/coverage.py)."""
        return await self._coverage_entries()

    async def get_coverage(self, insurer_query: str) -> CoverageEntry | None:
        """Look up one insurer by name or acronym.

        Exact normalized match first (unchanged behavior). When that fails, a
        tolerant prefix match lets a common short name ("PAMI") resolve to a
        longer curated entry ("PAMI UGL X - XXXVII") so its verbatim coverage
        conditions still get attached. The tolerant branch is only honored when
        it is unambiguous: more than one entry sharing the prefix returns None
        rather than guessing (ADR 0008)."""
        query = normalize(insurer_query)
        if not query:
            return None
        entries = await self._coverage_entries()
        for entry in entries:
            if query == normalize(entry.name) or (
                entry.acronym and query == normalize(entry.acronym)
            ):
                return entry
        if len(query) < 3:
            return None
        candidates = [
            entry
            for entry in entries
            if normalize(entry.name).startswith(query)
            or (entry.acronym and normalize(entry.acronym).startswith(query))
        ]
        if len(candidates) == 1:
            return candidates[0]
        return None

    async def get_study(self, name: str) -> StudyEntry | None:
        """Look up one study by LabWin abbreviation or alternative name."""
        query = normalize(name)
        if not query:
            return None
        for entry in await self._studies_entries():
            if query == normalize(entry.labwin_abbreviation):
                return entry
            if any(query == normalize(alias) for alias in entry.alternative_names):
                return entry
        return None

    # -- fetching & caching -------------------------------------------------

    async def _coverage_entries(self) -> list[CoverageEntry]:
        return await self._cached("coverage", self._coverage_sheet_id, self._parse_coverage)

    async def _studies_entries(self) -> list[StudyEntry]:
        # The sheet, once migrated by the client, wins over the local mock CSV.
        if not self._studies_sheet_id and self._studies_file_path is not None:
            return self._parse_studies(self._read_local_csv(self._studies_file_path))
        return await self._cached("studies", self._studies_sheet_id, self._parse_studies)

    @staticmethod
    def _read_local_csv(path: Path) -> list[list[str]]:
        try:
            with path.open(encoding="utf-8", newline="") as handle:
                return list(csv.reader(handle))
        except OSError as exc:
            raise KnowledgeUnavailable(f"studies file unreadable: {exc}") from exc

    async def _cached(self, key: str, sheet_id: str, parse) -> list:
        cached = self._cache.get(key)
        if cached is not None and self._clock() - cached[0] < self._ttl:
            return cached[1]
        try:
            rows = await self._fetch_values(sheet_id)
            entries = parse(rows)
        except KnowledgeUnavailable:
            raise
        except Exception as exc:
            # Expired-or-empty cache + fetch failure: refuse rather than guess.
            log.warning("knowledge.fetch_failed", sheet=key, error=str(exc))
            raise KnowledgeUnavailable(f"could not refresh {key} sheet: {exc}") from exc
        self._cache[key] = (self._clock(), entries)
        log.info("knowledge.refreshed", sheet=key, entries=len(entries))
        return entries

    @property
    def service_account_email(self) -> str | None:
        """Who a sheet must be shared with for `fetch_rows` to read it."""
        return (self._info or {}).get("client_email")

    async def fetch_rows(self, sheet_id: str, gid: int | None = None) -> list[list[str]]:
        """Every row of one tab (the first, or the one with `gid`) of any
        spreadsheet shared with the service account. Used by the panel import;
        raises `SheetAccessError` on 403/404."""
        range_ = DEFAULT_RANGE
        if gid is not None:
            meta = await self._get(
                f"{SHEETS_BASE_URL}/{sheet_id}", {"fields": "sheets.properties(sheetId,title)"}
            )
            titles = {
                sheet["properties"]["sheetId"]: sheet["properties"]["title"]
                for sheet in meta.get("sheets", [])
            }
            if gid not in titles:
                raise SheetAccessError(404, f"no tab with gid {gid}")
            range_ = "'{}'!{}".format(titles[gid].replace("'", "''"), DEFAULT_RANGE)
        payload = await self._get(
            f"{SHEETS_BASE_URL}/{sheet_id}/values/{range_}", {"majorDimension": "ROWS"}
        )
        return payload.get("values", [])

    async def _fetch_values(self, sheet_id: str) -> list[list[str]]:
        if not sheet_id:
            raise KnowledgeUnavailable("sheet id not configured")
        return await self.fetch_rows(sheet_id)

    async def _get(self, url: str, params: dict) -> dict:
        token = self._token_provider()
        headers = {"Authorization": f"Bearer {token}"}
        client = self._client or httpx.AsyncClient(timeout=10.0)
        try:
            response = await client.get(url, headers=headers, params=params, timeout=10.0)
        except httpx.HTTPError as exc:
            raise KnowledgeUnavailable(f"sheets API unreachable: {exc!r}") from exc
        finally:
            if self._client is None:
                await client.aclose()
        if response.status_code in (403, 404):
            raise SheetAccessError(response.status_code, f"sheets API {response.status_code}")
        response.raise_for_status()
        return response.json()

    def _parse_coverage(self, rows: list[list[str]]) -> list[CoverageEntry]:
        parsed = parse_coverage_rows(rows)
        if parsed.missing_columns:
            # Named consequences, not just names: `labwin_code` absent means
            # every order fails the F3.2 insurer gate, which reads as a
            # mysterious derivation unless this line is findable in the logs.
            log.warning(
                "knowledge.columns_missing",
                sheet="coverage",
                missing=sorted(parsed.missing_columns),
                blocks_orders="labwin_code" not in parsed.present_fields,
            )
        return parsed.entries

    def _parse_studies(self, rows: list[list[str]]) -> list[StudyEntry]:
        if not rows:
            return []
        header = find_header(rows, STUDIES_HEADER_ALIASES, "labwin_abbreviation")
        columns, missing = map_headers(rows[header], STUDIES_HEADER_ALIASES, "labwin_abbreviation")
        if missing:
            log.warning("knowledge.columns_missing", sheet="studies", missing=sorted(missing))
        entries = []
        for row in rows[header + 1 :]:
            abbreviation = _cell(row, columns.get("labwin_abbreviation"))
            if not abbreviation:
                continue
            aliases_raw = _cell(row, columns.get("alternative_names"))
            entries.append(
                StudyEntry(
                    labwin_abbreviation=abbreviation,
                    alternative_names=[a.strip() for a in aliases_raw.split(",") if a.strip()],
                    fasting_hours=_parse_optional_int(_cell(row, columns.get("fasting_hours"))),
                    preanalytic_requirements=_cell(row, columns.get("preanalytic_requirements")),
                    required_data=_cell(row, columns.get("required_data")),
                )
            )
        return entries

    # -- auth -----------------------------------------------------------------

    def _service_account_token(self) -> str:
        """Self-signed service-account JWT for the Sheets API. Signed locally
        by google-auth (no OAuth token exchange round-trip); refreshed when
        close to expiry."""
        if self._info is None:
            raise KnowledgeUnavailable("Google service account not configured")
        from google.auth import jwt

        if self._credentials is None:
            self._credentials = jwt.Credentials.from_service_account_info(
                self._info, audience=SHEETS_AUDIENCE
            )
        if not self._credentials.valid:
            self._credentials.refresh(None)  # local signing, no HTTP
        token = self._credentials.token
        return token.decode() if isinstance(token, bytes) else token
