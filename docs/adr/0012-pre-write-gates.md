# ADR 0012 — Pre-write gates against the LabWin tables (Nomen/ObraSoc/Medicos)

**Date:** 2026-08-10 · **Status:** accepted · **Amended:** 2026-09-21

## Context

F3 writes orders (`POST /Pacientes`). Before any write the interpreted order
must be validated against LabWin's own nomenclator: an order containing a
practice LabWin doesn't know, or an insurer it can't map to an `ObraSoc` code,
would fail or corrupt the write. The roadmap carried the gates from F2 in
"report-only" mode; with real writes imminent, Mariano decided (2026-08-10)
that **critical findings block**: they derive to a human instead of writing
unvalidated (AGENTS.md principle 2 — if it doesn't validate, never a doubtful write).

## Decisions

**1. Gates are pure functions.** `app/services/gates.py` takes the raw
`OrderExtraction` + the `Nomen`/`ObraSoc`/`Medicos` rows and returns a
`GatesReport(critical, validated_data, findings)`. Matching is deterministic
and conservative, in that order: exact `Abrev`, exact `Nombre`, then a
*unique* one-way name substring. Any ambiguity is "unknown" — the code never
guesses which practice code the patient meant.

**2. Critical findings block; non-critical are best-effort.** A practice
without a `Nomen` match, an insurer whose `labwin_code` is missing or absent
from `ObraSoc`, and a coverage that does not accept photo orders all set
`critical=True` → `DERIVADO_HUMANO`. An unknown doctor is a warn: the write
proceeds with what maps (NumMedico null).

**Amendment 2026-09-21.** Acto Bioquímico (and the same name with punctuation)
is not a LabWin study: the gates omit it (`status=skipped`) instead of treating
it as unknown. If an order has only administrative lines left, that is still
critical. Confirm copy and `match_practices` use the same helper so chat and
photo cannot disagree.

**3. Gates run once the coverage is settled**, in both entry points: the photo
outcome (`_route_extraction`) and the text path where the patient names the
insurer or picks a candidate (`_decide_verifying_text`). Tables are fetched
through `LabWinProvider.fetch_table` (path form `GET /Table`); since the
`ObraSoc`/`Nomen`/`Medicos` codes are identical across sedes (client-confirmed),
any sede's read serves the tenant.

**4. Unavailable tables block.** If the reader is wired but returns no tables
(no sede, LabWin unreachable), the flow derives — a write never skips
validation. If the reader is not wired at all, gates are skipped (test/dev
shape; production always wires it).

**5. `validated_data` is persisted on the order.** The gate output (Mutual
code, practice `Abrev`/`Codigo`, `NumMedico`, the findings report) lands in
`orders.validated_data` in the same transaction as the state change — it both
feeds the F3.5 intake payload and records why an order was blocked.

## Consequences

- **Fixed a latent F2 bug:** the settlement facts (`order_coverage`,
  `order_document_number`) were being merged in memory for routing but **never
  written to `conversations.context`** (the F2 flow tests were written but
  never run). `_settle_coverage` now persists them via the decision's
  `context_updates`, so a multi-step flow keeps its coverage and DNI.
- `coverage.accepts_photo_order` starts being enforced (the column existed and
  was read but unused). **Confirmed with Mariano in the F3.2 review.**
- The roadmap's "report-only gates" wording is amended: findings are still
  reported (in `validated_data.report` and logs), but critical ones now block.
