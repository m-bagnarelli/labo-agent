# ADR 0021 — `mock_labwin` is staging's LabWin, and staging writes for real

**Date:** 2026-08-22 · **Status:** accepted · **Amends:** ADR 0018 · **Amended:** 2026-09-21

## Context

Two facts, found while analysing a live conversation:

- **Every LabWin read had been broken since it was written.** `_get` called
  `client.get(url, json=payload)`, and httpx's convenience helpers refuse a body
  on GET. LabWin's read contract is "GET optionally with a JSON body"
  (`docs/labwin-api.md`), so the intent was right and the call was not. All
  three readers went through it — `find_patient`, the gate tables, the write's
  verify — so none had ever run against a real client. The `gates.reader_failed`
  warnings seen for weeks were this, not a laboratory that was down.
- **`orders.validated_data` was empty in every row.** F3.2 shipped in F3 and had
  never once produced output.

Meanwhile the laboratory's own LabWin is not reachable from Railway, so waiting
for it meant the gates and the write stayed unexercised indefinitely.

Mariano's first instruction was to keep `DRY_RUN=true` and have the closing
*simulate* a production response. Wiring the mock makes that unnecessary: a
write to the mock is a real write to a real system that returns a real
`Numero`, so the production closing is **true** rather than convincing. Mariano
took that instead (2026-08-22).

## Decisions

**1. `mock_labwin` runs as its own Railway service in staging**, from the same
repo with its own config file (`railway.mock.json`): different start command,
and no `alembic upgrade head` pre-deploy, since it has no database at all.

**2. Private network only.** `mock-labwin.railway.internal:8080`, no public
domain. The mock has no authentication, so a public URL would be an open write
endpoint.

**3. Staging gets its own tenant file.** `tenants.staging.json` points every
sede at the mock; `TENANTS_CONFIG_PATH` already existed in `Settings`, so this
needs no new config surface and production is untouched. **The sede slugs are
deliberately identical** to `tenants.json`: `conversations.sede_id` and
`labwin_writes.sede_id` already hold `sede-sur`, and renaming would orphan them.

**4. `DRY_RUN=false` in staging.** ADR 0018 tied two things to this flag on
purpose — real writes, and gates that block instead of reporting. Both are
wanted here, and the tie is what makes it safe to flip one switch.

**5. The mock's data is extended to represent a real order.** `ObraSoc` gains
BRISTOL MEDICINE; `Nomen` gains hepatograma, ionograma, urea-y-creatinina and a
combined lipid row. This is mock data, not clinical information.

**6. `_match_nomen` returns on an exact name match.** Its docstring always
promised "exact abbreviation, exact name, then a unique one-way substring", but
the implementation collected the exact hit and the substring hits into one list
and called anything over one ambiguous. "COLESTEROL TOTAL / LDL / HDL /
TRIGLICERIDOS" matched its own row plus two others and resolved to nothing.

## Consequences

- **The gates now block on staging.** An order that does not validate derives,
  for real. That is the point — but it also means a mismatch stops the demo
  rather than being logged.
- **`AC. URICO` was added to the mock so one real order would pass**, which is
  tuning the mock to the answer. Recorded plainly because the general gap it
  papers over is real: `Nomen` matching has no synonym layer, so the laboratory's
  own `Nomen` plus a differently-worded order will fail the same way.
  **2026-09-21:** `PLAQUETAS,RECUENTO DE` is a second `HEM` / `660101` row (same
  code as hemograma). Intake de-dupes `Determinaciones` by `Abrev` so the write
  is one hemograma, not two.   `CORTISOL PLASMATICO` (`COR` / `660344`) and
  `INSULINA SERICA` (`INSU` / `660345`) are catalog rows so a live photo
  stops deriving.   `ADN` (`ADN` / `660346`) is a catalog row so a patient
  who names that study matches instead of handing off as unmatched.
  The same day, the mock gained the lab's own practice list (`660347`–`660375`).
  `UREMIA` is a second `URE` / `660020` row and `VDRL` is a second `VDR` /
  `660375` row. `VIH` is a second `HIV` / `660374` row, because the catalog
  name is spelled HIV and patients write VIH. TSH and PSA names were aligned to that list. Studies already
  matched under another abbreviation (`HBA1C`, `CREA`, `URI`, `PXE`) were left
  as they were. `INSULINA GERICA` was not added: the row is `INSULINA SERICA`.
- Staging's `DATABASE_URL` still points at the staging Postgres; only the LabWin
  endpoint moved. `/reset` and the panel are unaffected.
- Production keeps `tenants.json` and `DRY_RUN=true`. Wiring it stays an F3-prep
  step (ADR 0015), and it must **not** inherit `TENANTS_CONFIG_PATH`.
- Unverified at the time of writing: that the api actually reaches the mock over
  the private network. No endpoint triggers a LabWin read without a real
  conversation, so the proof is the first order sent through staging.
  **Still unverified 2026-08-30** (ADR 0023): the mapping/data side is fixed
  in-repo; reachability and a live WhatsApp photo remain a staging-only check.
