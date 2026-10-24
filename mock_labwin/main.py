"""Mock of the LabWin (Biodata) web service.

Implements the contract documented in docs/labwin-api.md so F2/F3 can be built
and tested before the laboratory's proxy is reachable. Data is invented and
lives in memory: writes are visible to later reads, and everything resets on
restart. This is a test fixture, not a database.

Run it with:

    uvicorn mock_labwin.main:app --port 8078

Deliberate fidelity choices, because getting them wrong would bake false
assumptions into the real client:

- Every value in a RecordSet is a string, including numbers and booleans.
- Reads always answer {"State","RecordSetCount","RecordSet"}.
- Patient queries that omit FechaBegin/FechaEnd are rejected, as the real
  server requires them to bound load.

One invention: the real service's error format is undocumented (see
docs/assumptions.md #2), so validation failures here answer HTTP 400 with
{"State": "Error", "Message": ...}. Do not rely on that shape in app code —
treat any non-200 as a failure until Biodata documents it.
"""

import base64
import json
import os
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

DATA_PATH = Path(__file__).parent / "data.json"

# Tables whose rows carry nested Determinaciones/Resultados and support the
# date-range, projection and PDF options.
PROTOCOL_TABLES = {"pacientes", "turnos"}

# Query fields that identify a protocol directly and therefore do not need a
# date range (per docs/labwin-api.md).
DIRECT_QUERY_FIELDS = {"numero", "sucursal", "fecha"}


def load_data() -> dict[str, Any]:
    raw = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    return {k: v for k, v in raw.items() if not k.startswith("_")}


class MockLabWin:
    """Holds the in-memory dataset and answers queries against it."""

    def __init__(self, data: dict[str, Any] | None = None):
        self.data = data if data is not None else load_data()
        # Distinct from the seed protocols (74350+) and from any real LabWin
        # sequence the laboratory would issue. Operators see 990001+ in the
        # dossier and know the write hit this mock, not the lab.
        self._next_numero = 990000

    def resolve_table(self, name: str) -> str | None:
        """Table names are matched case-insensitively (the API accepts both
        /Pacientes and /pacientes)."""
        return next((t for t in self.data if t.lower() == name.lower()), None)

    def structure(self, table: str) -> list[dict[str, str]]:
        return self.data[table]["fields"]

    def rows(self, table: str) -> list[dict[str, Any]]:
        return self.data[table]["rows"]

    def next_numero(self) -> str:
        self._next_numero += 1
        return str(self._next_numero)


def envelope(records: list[Any]) -> dict[str, Any]:
    return {"State": "Ok", "RecordSetCount": len(records), "RecordSet": records}


def error(message: str, status_code: int = 400) -> JSONResponse:
    return JSONResponse({"State": "Error", "Message": message}, status_code=status_code)


def to_yyyymmdd(value: str) -> str:
    """Rows store dates as dd-mm-yyyy; queries use yyyymmdd."""
    parts = value.split("-")
    if len(parts) == 3 and len(parts[0]) == 2:
        day, month, year = parts
        return f"{year}{month}{day}"
    return value.replace("-", "")


def is_complete(row: dict[str, Any]) -> bool:
    """A protocol is complete when every practice is loaded *and* validated."""
    determinaciones = row.get("Determinaciones") or []
    if not determinaciones:
        return False
    return all(d.get("Cargado") == "1" and d.get("Validado") == "1" for d in determinaciones)


def apply_projection(row: dict[str, Any], fields: str) -> dict[str, Any]:
    """Fields is a comma-separated projection; D. and R. prefixes select
    Determinaciones and Resultados fields respectively."""
    top, det, res = [], [], []
    for raw in fields.split(","):
        name = raw.strip()
        if not name:
            continue
        if name.startswith("D."):
            det.append(name[2:])
        elif name.startswith("R."):
            res.append(name[2:])
        else:
            top.append(name)

    projected = {k: v for k, v in row.items() if k in top}
    if det or res:
        projected_dets = []
        for d in row.get("Determinaciones") or []:
            pd = {k: v for k, v in d.items() if k in det}
            if res:
                pd["Resultados"] = [
                    {k: v for k, v in r.items() if k in res} for r in d.get("Resultados") or []
                ]
            projected_dets.append(pd)
        projected["Determinaciones"] = projected_dets
    return projected


def strip_internal(row: dict[str, Any]) -> dict[str, Any]:
    """Fields prefixed with _ are mock bookkeeping and never leave the server."""
    return {k: v for k, v in row.items() if not k.startswith("_")}


def attach_pdf(row: dict[str, Any], want_name: bool, want_base64: bool) -> None:
    """Attach the printed report. Only complete protocols get one, matching the
    server-side configuration the laboratory uses."""
    if not (want_name or want_base64):
        return
    if not is_complete(row):
        return
    numero = row.get("Numero", "0")
    if want_name:
        row["PDFFileName"] = f"C:\\LabWin\\Informes\\{numero}.pdf"
    if want_base64:
        content = f"%PDF-1.4 mock report for protocol {numero}".encode()
        row["PDFBase64"] = base64.b64encode(content).decode()


def matches_filters(row: dict[str, Any], query: dict[str, Any]) -> bool:
    """Match a protocol row against the documented searchable fields."""
    checks = {
        "Numero": "Numero",
        "Sucursal": "Sucursal",
        "Fecha": "Fecha",
        "TipoDoc": "TipoDoc",
        "HClin": "HClin",
        "Mutual": "Mutual",
        "NumMedico": "NumMedico",
        "NumDeriv": "NumDeriv",
        "Carnet": "Carnet",
        "Nclin": "NClin",
    }
    for query_key, row_key in checks.items():
        wanted = query.get(query_key)
        if wanted in (None, ""):
            continue
        actual = row.get(row_key, "")
        if query_key == "Fecha":
            if to_yyyymmdd(str(actual)) != to_yyyymmdd(str(wanted)):
                return False
        elif str(actual) != str(wanted):
            return False

    name = query.get("Nombre")
    if name:
        if str(name).upper() not in str(row.get("Nombre", "")).upper():
            return False
    return True


def in_date_range(row: dict[str, Any], begin: str, end: str, use_last_modified: bool) -> bool:
    field = (
        row.get("_LastModified") if use_last_modified else to_yyyymmdd(str(row.get("Fecha", "")))
    )
    if not field:
        return False
    return begin <= str(field) <= end


def query_protocols(
    store: MockLabWin, table: str, query: dict[str, Any], novedades: bool = False
) -> list[dict[str, Any]] | JSONResponse:
    direct = any(str(query.get(k, "")) for k in ("Numero", "Sucursal", "Fecha"))
    begin, end = query.get("FechaBegin"), query.get("FechaEnd")

    # The real server demands a bounded window for anything but a direct
    # protocol lookup, to avoid overloading LabWin.
    if novedades or not direct:
        if not begin or not end:
            return error("FechaBegin and FechaEnd are required (yyyymmdd) for this query")

    use_last_modified = bool(query.get("UseLastModifiedDate"))
    send_all = bool(query.get("EnviarTodos"))
    completo = query.get("Completo")
    fields = query.get("Fields")
    want_name = bool(query.get("PDFFileName"))
    want_base64 = bool(query.get("PDFBase64"))

    results = []
    for original in store.rows(table):
        if begin and end and not in_date_range(original, begin, end, use_last_modified):
            continue
        if not (novedades and send_all) and not matches_filters(original, query):
            continue
        if completo == "1" and not is_complete(original):
            continue
        if completo == "0" and is_complete(original):
            continue

        row = deepcopy(strip_internal(original))
        attach_pdf(row, want_name, want_base64)
        if fields:
            projected = apply_projection(row, fields)
            for key in ("PDFFileName", "PDFBase64"):
                if key in row:
                    projected[key] = row[key]
            row = projected
        results.append(row)
    return results


def create_app(store: MockLabWin | None = None) -> FastAPI:
    app = FastAPI(title="mock-labwin", docs_url="/docs")
    app.state.store = store or MockLabWin()

    async def read_body(request: Request) -> dict[str, Any]:
        """Reads are documented as GET with a JSON body; an absent or invalid
        body simply means no filters."""
        raw = await request.body()
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}

    def check_auth(request: Request) -> JSONResponse | None:
        expected = os.environ.get("MOCK_LABWIN_BEARER_TOKEN", "")
        if not expected:
            return None
        header = request.headers.get("Authorization", "")
        if header != f"Bearer {expected}":
            return error("unauthorized", status_code=401)
        return None

    def answer_table(store: MockLabWin, table_name: str, query: dict[str, Any]):
        table = store.resolve_table(table_name)
        if table is None:
            return error(f"unknown table: {table_name}", status_code=404)

        if table.lower() in PROTOCOL_TABLES:
            result = query_protocols(store, table, query)
            if isinstance(result, JSONResponse):
                return result
            return envelope(result)

        field, value = query.get("Field"), query.get("Value")
        rows = [strip_internal(r) for r in store.rows(table)]
        if field:
            rows = [r for r in rows if str(r.get(field, "")) == str(value)]
        return envelope(rows)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "mock-labwin", "backend": "mock"}

    @app.get("/")
    async def read_root(request: Request):
        if (denied := check_auth(request)) is not None:
            return denied
        query = await read_body(request)
        table_name = query.get("Table")
        if not table_name:
            return error("Table is required")
        table = request.app.state.store.resolve_table(table_name)
        if table is None:
            return error(f"unknown table: {table_name}", status_code=404)
        # Without a filter the request asks for the table structure.
        if not query.get("Field") and table.lower() not in PROTOCOL_TABLES:
            if len(query) == 1:
                return envelope(request.app.state.store.structure(table))
        return answer_table(request.app.state.store, table_name, query)

    @app.post("/")
    async def write_root(request: Request):
        if (denied := check_auth(request)) is not None:
            return denied
        payload = await read_body(request)
        table_name = payload.get("Table")
        if not table_name:
            return error("Table is required")
        store: MockLabWin = request.app.state.store
        table = store.resolve_table(table_name)
        if table is None:
            return error(f"unknown table: {table_name}", status_code=404)
        if table.lower() == "pacientes":
            return create_protocol(store, table, payload)
        row = {k: str(v) for k, v in payload.items() if k != "Table"}
        row["Numero"] = store.next_numero()
        store.rows(table).append(row)
        return {"Numero": row["Numero"]}

    @app.get("/novedades")
    async def novedades(request: Request):
        if (denied := check_auth(request)) is not None:
            return denied
        query = await read_body(request)
        store: MockLabWin = request.app.state.store
        result = query_protocols(store, "Pacientes", query, novedades=True)
        if isinstance(result, JSONResponse):
            return result
        return envelope(result)

    @app.post("/{table_name}")
    async def write_table(table_name: str, request: Request):
        if (denied := check_auth(request)) is not None:
            return denied
        payload = await read_body(request)
        store: MockLabWin = request.app.state.store
        table = store.resolve_table(table_name)
        if table is None:
            return error(f"unknown table: {table_name}", status_code=404)
        if table.lower() == "pacientes":
            return create_protocol(store, table, payload)
        row = {k: str(v) for k, v in payload.items() if k != "Table"}
        row["Numero"] = store.next_numero()
        store.rows(table).append(row)
        return {"Numero": row["Numero"]}

    @app.get("/{table_name}")
    async def read_table(table_name: str, request: Request):
        if (denied := check_auth(request)) is not None:
            return denied
        query = await read_body(request)
        return answer_table(request.app.state.store, table_name, query)

    @app.get("/{table_name}/{field}/{value}")
    async def read_table_filtered(table_name: str, field: str, value: str, request: Request):
        if (denied := check_auth(request)) is not None:
            return denied
        query = await read_body(request)
        query.update({"Field": field, "Value": value, field: value})
        return answer_table(request.app.state.store, table_name, query)

    return app


def create_protocol(store: MockLabWin, table: str, payload: dict[str, Any]) -> dict[str, str]:
    """Create an order. Mirrors POST /Pacientes: demographics plus
    Determinaciones[], answering with the assigned protocol number.

    Note for F3: this accepts duplicates silently, exactly like the real
    service is assumed to (docs/assumptions.md #2). Never blind-retry a create.
    """
    numero = store.next_numero()
    sucursal = str(payload.get("Sucursal", "0"))
    row: dict[str, Any] = {
        k: str(v) for k, v in payload.items() if k not in {"Table", "Determinaciones"}
    }
    row["Numero"] = numero
    row["Sucursal"] = sucursal
    row.setdefault("Fecha", datetime.now(UTC).strftime("%d-%m-%Y"))
    row.setdefault("Hora", "09:00")

    determinaciones = []
    for d in payload.get("Determinaciones") or []:
        abrev = str(d.get("Abrev", ""))
        catalog = next(
            (n for n in store.rows("Nomen") if n["Abrev"].upper() == abrev.upper()), None
        )
        determinaciones.append(
            {
                "Abrev": abrev,
                "Nombre": catalog["Nombre"] if catalog else "",
                "Codigo": catalog["Codigo"] if catalog else "",
                "Precio": catalog["Precio"] if catalog else "",
                "Facturar": str(d.get("Facturar", "1")),
                "Informar": str(d.get("Informar", "1")),
                "TrajoMuestra": str(d.get("TrajoMuestra", "0")),
                "Cargado": "0",
                "Validado": "0",
                "Resultados": [],
            }
        )
    row["Determinaciones"] = determinaciones
    store.rows(table).append(row)
    return {"Numero": numero, "Sucursal": sucursal, "Suc_Numero": sucursal}


app = create_app()
