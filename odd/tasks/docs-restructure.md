# Docs restructure — align documentation to gentle-ai / ODD

Owner: Mariano · Started 2026-10-24 · Large ODD task
Goal: rework project documentation into a 3-layer model aligned with the gentle-ai harness (ODD + Engram), cutting cognitive load without losing live rationale.

## Specs

- **S1** Three-layer documentation model:
  - Layer 1 (live truth, kept current): `AGENTS.md`, `docs/architecture.md`, `docs/database.md`, `docs/glossary.md`, `docs/labwin-api.md`, `docs/assumptions.md`, `docs/runbook.md`.
  - Layer 2 (planning, owned by ODD + Engram): `docs/roadmap.md` slimmed to a coarse strategic map (phases, open gaps, production blockers — no per-micro-increment status); in-flight detail lives in `odd/tasks/<feature>.md` + Engram mirror.
  - Layer 3 (history, append-only/archivable): `docs/changelog.md` (keep current quarter live; `docs/changelog-archive/AAAA-Qn.md` for older); ADRs limited to the Current set.
- **S2** ADR cleanup — delete dead ADRs the SAFE way:
  - Delete the 21 Superseded ADRs: 0002, 0006, 0008, 0010, 0019, 0022, 0029, 0030, 0031, 0032, 0033, 0038, 0039, 0041, 0042, 0043, 0044, 0045, 0047, 0069. (pure dead mechanism)
  - Mostrador-era (14): 0036, 0037, 0040, 0049, 0050, 0051, 0052, 0053, 0054, 0055, 0056, 0057, 0058, 0059. FIRST absorb each decision marked "Holds" into `docs/architecture.md` «How it works today»; review the "revisar" ones (0036, 0040, 0052, 0057) individually; THEN delete. No live policy may be lost (project principle #4: heredar, no regenerar).
  - After deletion `docs/adr/` holds only the ~50 Current ADRs.
- **S3** Fix every dangling ADR reference left by deletions (AGENTS.md kickoff, architecture, changelog, roadmap, runbook, other ADRs). Update `docs/adr/README.md` so the Superseded + Mostrador-era tables are gone/reflect the new state.
- **S4** Rewrite the closure rule in `AGENTS.md` «Modo de trabajo» to the ODD-aligned, lighter version: on close (ODD step 7) → update `architecture.md` if a rule changed; add a changelog line; tick the roadmap; ADR only for a real decision; Engram save (ODD already requires it). Remove the double-tracking with ODD.
- **S5** Update `AGENTS.md` doc map + «Estado actual» pointer and the changelog/roadmap/architecture cross-doc notes so they describe the new 3-layer model and the new closure rule. Add a changelog entry (English) for this restructure and an ADR if the decision is non-trivial (likely amends ADR 0001 "Documentation structure").

## Tasks

- T1 (S2,S3) Delete 21 Superseded ADRs; fix references; update ADR index. — route: inline
- T2 (S2,S3) Absorb Mostrador-era "Holds" into architecture.md, review "revisar", delete 14; fix references; update index. — route: inline
- T3 (S2,S1) Slim roadmap.md to strategic map; move done/historical detail to phases/ or collapse. — route: inline
- T4 (S1) Create docs/changelog-archive/ convention + rule (no forced split of the current single month). — route: inline
- T5 (S4) Rewrite the AGENTS.md closure rule to the ODD-aligned version. — route: inline
- T6 (S5) Update AGENTS.md doc map + cross-doc notes + changelog entry + ADR 0001 amendment. — route: inline

## Log

- L1 (user, verbatim): "Todo lo que es documentar el proyecto, documentacion general, etc es algo que quiero reveer completamente y alinearme a lo que vos me propongas y a como vos trabajes mejor."
- L2 (decision): Full 3-layer model approved.
- L3 (decision): Delete dead ADRs the SAFE way — Superseded now; Mostrador-era absorbed into architecture.md then deleted (no live policy lost).
- L4 (finding): changelog spans only 2026-09-23..2026-10-23 (one month); establish archive convention, do not force-split now.

## Close (2026-10-24)

- T1 ✅ 20 Superseded ADRs deleted (git rm), dangling links fixed (assumptions, architecture, phases/), index Superseded table → note.
- T2 ✅ 14 Mostrador-era ADRs: still-live policy folded into architecture.md «How it works today» (insurer-only FAQ accept, header breadcrumbs trimmed), 4 "revisar" confirmed as dead mechanism (decide()/render()/compose/Haiku, replaced by ADR 0061), then deleted; index Mostrador table → note; intro rewritten.
- T3 ✅ roadmap.md 267 → 92 lines: done collapsed to one line each, open tracks/gaps/blockers preserved, phase-gate header softened to ODD.
- T4 ✅ docs/changelog-archive/README.md convention; changelog header → ODD closure + archive note (no forced split, single quarter).
- T5 ✅ AGENTS.md closure rule rewritten ODD-aligned (3 layers + Engram save; golden still needs OK).
- T6 ✅ AGENTS.md doc map (roadmap desc, changelog-archive, odd/tasks rows); ADR 0001 amendment 2026-10-24; changelog entry 2026-10-24.
- Verified: 65 Current ADRs remain; zero dangling markdown links to deleted ADRs; git shows 34 D, 11 M, 2 ??.
- KNOWN DEVIATION: AGENTS.md is 11.8 KB, over the ADR 0001 ≤10 KB budget (gentle-ai governance added). Trimming «Estado actual» is a separate follow-up.
- NOT DONE (out of scope, by design): no commit (user decision); no golden run (costs credits).

## Follow-ups before commit (2026-10-24)

- T7 ✅ `.cursor/rules/labo.mdc` (alwaysApply) synced to gentle-ai: governance line, test-first default, ODD-light closure. Old "no tests without OK" rule removed.
- T8 ✅ roadmap «Engineering gaps (2026-10 external audit — verified)»: 4 critical + 7 high + testing debt, with file:line and Engram topic `audit/external-2026-10`.
- T9 ✅ AGENTS.md trimmed 11849 → 10231 bytes (under ADR 0001 ≤10 KB): «Estado actual» bullets compressed, long "Antes de producción" enumeration moved to roadmap «Production blockers».
- T10 ✅ assumptions.md row 8: staging has no real patients (Mariano 2026-10-24); DRY_RUN fake closing is a go-live gate, not live today.
