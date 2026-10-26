# LabWin (Biodata) web service — API contract

Source: Biodata's «LabWin WebService» PDF (full text extracted and condensed here; the PDF remains the authoritative original). It left the tree in `5aa3304`; read it with `git show 5aa3304^:docs/LabWin__WebService.pdf > /tmp/labwin.pdf`. The mock in `mock_labwin/` must honor this contract.

## Transport & auth

- REST over **plain HTTP** on the lab's LAN (e.g. `http://192.168.1.46:8078`). Exposed to the internet through an nginx reverse proxy at `https://<lab-host>` (the laboratory's public hostname, set per sede as `labwin_base_url` in `tenants.json`) (per-sede routing pending, see `docs/assumptions.md` #1).
- Optional static `Authorization: Bearer <token>` header, configured server-side.
- JSON request/response. `200 OK` on success, standard HTTP codes otherwise. **No error-code table is documented** — requested from Biodata (assumption #2).
- Reads use **GET (optionally with a JSON body)**; writes use POST/PUT.

## Tables

Internal names (used in the API): `Pacientes` (orders/protocols), `Turnos` (appointments), `Medicos`, `DerBioq` (referring biochemists), `ObraSoc` (health insurers), `Nomen` (practice nomenclator), `LOrigen` (places of origin), `InterChg` (sample-collection posts), `Diagnos` (diagnoses).

Everything documented for `Pacientes` also works for `Turnos` (endpoint `/turnos`).

## Reads

Three equivalent forms:

1. `GET /` with body `{"Table":"Medicos"}` → **table structure**:
   `{"State":"Ok","RecordSetCount":N,"RecordSet":[{"FieldName":"Numero","FieldTitle":"Número","FieldType":"integer"}, ...]}`
2. `GET /` with body `{"Table":"Medicos","Field":"Numero","Value":"1"}` → rows matching the filter.
3. Path form: `GET /Medicos` (all rows) or `GET /Medicos/Numero/1` (filtered).

Response envelope is always `{"State":"Ok","RecordSetCount":N,"RecordSet":[...]}`. **All row values are strings**, including numbers and booleans (`"PorEMail":"0"`).

## Pacientes queries

Searchable fields: `Sucursal`+`Numero`, `Fecha`, `TipoDoc`+`HClin`, `Nombre` (`"APELLIDO, NOMBRE"`), `Mutual`, `NumMedico`, `NumDeriv`, `Carnet`, `Nclin`.

- Except for `Sucursal`+`Numero` and `Fecha`, every query **must** include `FechaBegin` and `FechaEnd` (`yyyymmdd`) to bound server load.
- Unique person identity in LabWin = `TipoDoc` + `HClin` (document type + number). `TipoDoc "0"` = DNI.
- Example body: `{"TipoDoc":"0","HClin":"12345678","FechaBegin":"20230101","FechaEnd":"20230131"}`

Row shape (abridged; see PDF pp. 5–7 for the full field list): demographics (`Numero`, `Fecha`, `Hora`, `HClin`, `TipoDoc`, `Nombre`, `Apellido`, `NombreDePila`, `Sexo`, `FNacim`, `Mutual`, `Carnet`, `Medico`, `NumMedico`, `Sucursal`, `Telefono`, `Celular`, `Email`, ...) plus nested:

```
"Determinaciones": [
  { "Abrev": "COL", "Nombre": "COLESTEROL TOTAL", "Cargado": "1", "Validado": "1", ...,
    "Resultados": [
      { "Nombre": "...", "Valor": "150", "Unidades": "mg/dL", "Metodo": "...", "ValorReferencia": "..." }
    ] }
]
```

### Query modifiers

- `Fields`: comma-separated projection. Prefix `D.` for Determinaciones fields, `R.` for Resultados. Example: `"Fields":"Sucursal,Numero,Nombre,D.Abrev,D.Codigo,R.Valor"`.
- `PDFFileName` / `PDFBase64` (booleans): include the printed report's file path / base64 content. Server-side config decides whether the PDF is sent only for complete protocols or always.
- `Completo`: `"1"` = only complete protocols (every requested practice loaded **and validated**), `"0"` = only incomplete, absent = all.

## Writes

- Generic: `POST /` with `{"Table":"InterChg", "Nombre":"ALTE. BROWN", ...}` → `{"Numero":"5"}` (assigned id).
- **Create order**: `POST /Pacientes` with demographics + practices:

```json
{
  "Table": "Pacientes",
  "HClin": "69691", "Nombre": "FERNANDEZ, ADALBERTO", "Sexo": "1", "FNacim": "28-02-1980",
  "Mutual": "1", "Medico": "PATITUCHI, ROBERTO", "NumMedico": "92", "Carnet": "29159962/00",
  "Telefono": "236-4445566", "Direccion": "...", "Localidad": "...",
  "Determinaciones": [
    {"Abrev": "GLU", "Facturar": "1", "Informar": "1", "TrajoMuestra": "1"}
  ]
}
```

Response: `{"Numero":"26127","Sucursal":"0","Suc_Numero":"0"}`.

The agent's DNI create request includes `TipoDoc: "0"` to match the documented patient identity key used by retry verification. The published PDF example above omits `TipoDoc`; confirm that the real LabWin accepts it before enabling API writes for a laboratory (assumptions #2).

**Idempotency is undocumented** → treat as non-idempotent: never blind-retry; verify whether the order already exists before retrying (AGENTS.md principle 5).

## /novedades

Like `/pacientes` but returns only protocols **added or modified** (record or any determination) in the window. Requires `FechaBegin`/`FechaEnd`; supports `Fields`, `PDFFileName`, `PDFBase64` identically. Extras:

- `EnviarTodos` (boolean): force-return every protocol in the window regardless of novelty.
- `UseLastModifiedDate` (boolean): contingency recovery — return everything *modified* within the window (e.g. after a dropped connection mid-sync).

## Facts confirmed by the client (not in the PDF)

- `ObraSoc`, `Medicos` and `Nomen` codes are **identical across the 3 sedes**; only the connection (URL/path) differs per sede.
