# Preingreso mode (lab without LabWin's API)

A per-tenant "no LabWin API" mode: the bot validates and prepares the order but
does not write to LabWin; reception loads it by hand. Closes the external-audit
CRITICAL #1 (DRY_RUN fake closing) by making "quedó registrada" depend on a real
write. Roadmap track «Preingreso without LabWin's API» (roadmap.md:54-58). ADR 0100.

## Specs

- **S1** (per-tenant mode). Mariano: «El agente ... va a tener la capacidad de
  cargar la orden en el sistema de gestion de Labwin. ... hay algunos
  laboratorios ... que no tienen el modulo de Labwin que viene con su API, por lo
  que, para esos laboratorios, no se hara la carga de la orden en el sistema sino
  que se dejara todo listo para que un operador del laboratorio haga el ingreso
  manual en Labwin con toda la informacion que necesita y que levanto el agente en
  la conversacion con el paciente.» → the mode lives **per-tenant** in
  `tenants*.json` (decision: "Per-tenant (laboratorio entero)").

- **S2** (write decision). The write happens only when the lab has the API **and**
  writes are not suppressed: `will_write = tenant.has_labwin_api AND NOT dry_run`.
  When `will_write` is false, nothing is written to LabWin.

- **S3** (validation source, homologated). Same gate logic (`gates.py` pure
  functions) in both modes; only the table source differs by mode (decision:
  "Live API con write ON, Postgres sin API"):
  - has API → live LabWin tables over the API (ADR 0018 guarantee intact: the
    write validates against the live nomenclator LabWin must accept).
  - no API → `GateTables` built from Postgres (imported catalog as `Nomen`,
    `ObraSoc` synthesized from the Postgres coverage config, `Medicos`
    best-effort/empty), no HTTP `fetch_table`.

- **S4** (preingreso closing, no fake "registrada"). When `will_write` is false,
  the patient never hears «quedó registrada». The closing head is **verbatim**:
  «Listo, ya tomé todos los datos de tu pedido. Cuando te acerques a {sede}, en
  recepción lo terminan de cargar y te hacen los estudios.» (decision: copy A).
  The usual bullets (estudios, cobertura, sede, horario) follow; **no Protocolo
  line** (decision: "Cierre sin protocolo (se carga después)"); nothing is
  re-sent to the patient when reception later enters the protocol.

- **S5** (manual-intake queue + panel). The preingreso case routes to a distinct
  conversation state `PREINGRESO` and a distinct panel group «Para cargar en
  LabWin» (`QueueGroup.PREINGRESO`); reception closes each with the existing
  «Finalizar → cargada a mano + protocolo» (ADR 0065 `CaseOutcome.LOADED_BY_HAND`).
  Backend (FSM transitions, take-control, admin router) and the admin-ui queue.

- **S6** (docs + ADR). ADR 0100 records the decision; architecture.md «How it
  works today», roadmap checkboxes, changelog, ADR index, glossary updated.

## Tasks

- **T1** · S1,S2,S6 · inline · ADR 0100 + per-tenant `has_labwin_api` flag
  (`domain/tenant.py`), threaded into the write decision in
  `services/desk/engine.py::process_write`. Unit test: the write decision. _(commit: ad8705e; process_write wiring deferred to T3 to avoid a broken intermediate)_
- **T2** · S3 · inline · Postgres-sourced `GateTables` for no-API tenants
  (`services/labwin_tables.py`, `ObraSoc` synthesis from coverage config). Unit
  tests: table building + ObraSoc synthesis. _(commit: 68139cb)_
- **T3** · S4 · inline · `templates.closing_preingreso` (copy A, no protocol) +
  the no-write branch in `process_write` that sends it and routes to manual
  intake instead of the fake closing. Unit test: closing output. Selector keys on
  `will_write`, not `protocol`. _(commit: ded5984)_

- **T4** · S5 · inline · `ConversationState.PREINGRESO` + `QueueGroup.PREINGRESO`
  (backend) and the admin-ui group «Para cargar en LabWin»; reuse the existing
  Finalizar `loaded_by_hand`. _(commit: c20cac5)_
- **T5** · S6 · inline · docs (architecture, roadmap, changelog, ADR index,
  glossary, README, AGENTS.md) + propose golden `--only` (needs OK). _(commit: 5cdd7fb; golden proposed, not run — costs credits)_

## Log

- **L1** (original request, verbatim): «Quiero empezar a atacar los issues de la
  auditoria que hicimos.»
- **L2**: triage → started with external-audit CRITICAL #1 (DRY_RUN fake closing),
  which is the roadmap track «Preingreso without LabWin's API». Mariano chose the
  full feature; RDD re-enabled for these fixes.
- **L4** (T4 decisions): the panel group is a first-class FSM state
  `PREINGRESO` + `QueueGroup.PREINGRESO` (not a filter over `DERIVADO_HUMANO`);
  backend and admin-ui done together. The SPA is in scope.
- **L3** (decisions): per-tenant mode (S1); validation homologated, source by mode
  (S3); closing without protocol, no re-send (S4); copy A (S4); `will_write =
  has_labwin_api AND NOT dry_run` unifies the DRY_RUN fix with the feature (S2).

## Status

**All five tasks done and delivered (2026-10-24).** Commits on
`feat/preingreso-no-labwin-api`, merged to `main` as `4899c93` through PR #205:

| Slice | Tasks | Commit |
|---|---|---|
| 1 | T1 flag + ADR 0100 | `ad8705e` |
| 1 | T2 gate tables from Postgres | `68139cb` |
| 1 | T3 preingreso closing (audit CRITICAL #1 fixed) | `ded5984` |
| 2 | T4 `PREINGRESO` state + panel group | `c20cac5` |
| 2 | T5 docs | `5cdd7fb` |

**Checks:** full suite 123 passed; `ruff check` clean; `tsc --noEmit` clean on
`admin-ui/`; `assess` medium on every slice (self-verification, no separate
verifier: no high-risk item escalated).

**Golden — declined (Mariano, 2026-10-24):** not run, it costs credits. The
written path is therefore not re-checked by a golden; the full suite (123
passed), the pure template test and the sections' `assess` are what covers it.
A golden for the preingreso path itself would also need a staging tenant with
`has_labwin_api: false` (config decision).

**Delivery — done (2026-10-24):** PR #205 merged into `main` (`4899c93`), and the
production configuration carries `has_labwin_api: false` for `dralorenzatti`.
The `DRY_RUN` variables were deleted from Railway in both environments once the
code that ignores them was on `main`.

**Native review (RDD): approved and burned** — lineage `review-2c974389ebf1c8c6`,
4/4 lenses. Two informational findings (R3-001 reliability, R4-001 resilience)
both on the audit-status default at `app/services/desk/engine.py:574-578`: the
status is derived from `has_labwin_api` before `will_write` is computed, and the
`labwin_writes` row still records the `/Pacientes` payload when nothing was
written. Non-blocking; not fixed.

**Next from the audit:** CRITICAL #2 (verify-before-retry) as its own feature.
