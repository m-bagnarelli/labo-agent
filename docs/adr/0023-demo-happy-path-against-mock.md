# ADR 0023 — Demo happy path against `mock_labwin`

**Date:** 2026-08-30 · **Status:** accepted · **Amends:** ADR 0012, ADR 0014, ADR 0021

## Context

AGENTS.md and the roadmap left one gap as "first thing next session": the API
reaching `mock-labwin` over Railway's private network was never verified, and
there had never been one end-to-end order with `orders.validated_data`
nonempty, a real `labwin_numero`, and a `labwin_writes` row that is not a
dry-run entry.

Reading the code and the live coverage sheet (not running WhatsApp or the
private network — this environment cannot) showed three concrete blockers,
only one of which is a code bug:

1. **Every LabWin read used to be broken** (`client.get(json=...)`, fixed in
   ADR 0021). That is why F3.2 never produced `validated_data`. The client
   call is now a real `request("GET", …, json=payload)`. The remaining
   question is reachability, which this VM cannot prove.
2. **The coverage sheet's `Código LabWin` column is empty on every row**,
   including BRISTOL and OSDE. The column they actually filled is
   `Código Mutual` (OSDE = 69; BRISTOL = empty). `KnowledgeProvider` only
   read `Código LabWin`, so `labwin_code` was `""` for every insurer. On
   staging (`DRY_RUN=false`) the F3.2 gate is critical and **every order
   would derive** with `{name} has no labwin_code`, even after the mock
   became reachable.
3. **BRISTOL has neither code.** The mock invented `ObraSoc.Numero` 77 so
   one real order would pass the *tables*. The gate does not look up
   ObraSoc by name — it looks up the sheet's `labwin_code`. Adding 77 to
   the mock does not unblock BRISTOL until the sheet cell is filled. The
   finding now says the cells are empty, so the leftover is "fill the
   sheet", not "guess which number to add to the mock".

The operator panel also could not tell a mock write from a laboratory
write: the dossier showed `labwin_numero` with no backend, and ADR 0014
omitted `validated_data` because nothing wrote it.

## Decisions

**1. `labwin_code` prefers `Código LabWin` and falls back to `Código Mutual`.**
The sheet's LabWin-named column stays authoritative when someone fills it.
Until then the number they already maintain is the ObraSoc `Numero` the
write needs. This is a column mapping fix, not a new matching rule: the
gate still blocks when both cells are empty (ADR 0018, on purpose).

**2. The missing-code finding names the empty cells.**
`"{name} has no labwin_code (sheet Código LabWin and Código Mutual are
empty)"`. When a code exists but is absent from ObraSoc the existing
`"labwin_code {code} not found in ObraSoc"` already names the number to
add to the mock.

**3. Mock ObraSoc carries the sheet's OSDE code (69).** The invented
`101 / OSDE BINARIO` row stays so seed protocols keep a consistent
`Mutual`. BRISTOL stays `77` as a placeholder, with an in-row note that
the sheet has no number. New `POST /Pacientes` protocols start at
**990001** so an operator can tell a mock write from the seed 74350+
rows and from a laboratory sequence.

**4. The admin dossier says the write hit the mock.**
`GET /admin/conversations/{id}` gains `labwin_backend` (`mock` | `lab`),
`labwin_write_status` (`success` | `failed` | `dry_run`), and
`order.validated_data`. `mock` is derived from the last write's sede URL
or, before any write, from the tenant file (staging points every sede at
`mock-labwin.railway.internal`). Patient-facing copy does not mention
the mock.

**5. `scripts/generate_sample_order.py` is the Bristol demo order.**
Seven practices matching the mock `Nomen` (hepatograma, ionograma, urea y
creatinina, lipid panel, ácido úrico, hemograma, glucemia). Fictional
patient. Fasting text still comes from `data/studies_mock.csv` and is
still unsigned (ADR 0022).

## Leftover — live on staging only

This environment cannot talk to Meta or to Railway's private network.
After deploy, the proof that closes the gap is:

1. `mock-labwin` health from the api service over
   `http://mock-labwin.railway.internal:$PORT` (or 8080 if that is the
   private port). A 200 with `"service": "mock-labwin"` is the
   reachability check — no public URL, by ADR 0021.
2. One WhatsApp photo of the Bristol sample (or the real Bristol order)
   through the full flow: coverage quoted from the sheet → sede → DNI →
   confirm → `POST /Pacientes`. Database: `orders.validated_data` nonempty,
   `orders.labwin_numero` in the 990001+ range, `labwin_writes.status =
   success` (not `dry_run`). Dossier: `labwin_backend=mock`.
3. **BRISTOL will still derive on the insurer gate** until someone puts a
   number in the sheet's `Código LabWin` or `Código Mutual` for
   `BRISTOL MEDICINE (Ex-FEMEBA AVELLANEDA)`. The finding will say the
   cells are empty. That number is then the `ObraSoc.Numero` to set on
   the mock (replace 77). An OSDE photo can complete today: the sheet
   holds 69 and the mock now has that row.

Production is untouched: `tenants.json` still points at the laboratory
host, `DRY_RUN` stays true, gates stay report-only there.

## Consequences

- Staging orders for any insurer that has a `Código Mutual` can pass the
  insurer gate once the mock ObraSoc has that number. OSDE is wired.
  BRISTOL is not, and must not be "fixed" by inventing a sheet value.
- The dossier can show gate findings without lying: null means the gates
  have not run; a report means they have. ADR 0014's "omit sections
  without data" still holds for patient history.
- `data/studies_mock.csv` abbreviations now match `Nomen.Abrev` (`HEM`,
  `TRI`, `ORI`, `UROC`) so the all-or-nothing preparation lookup (ADR
  0022) can resolve the demo order. The fasting hours were not changed
  and are still not clinically signed.
