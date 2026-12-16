# ADR 0001 — Documentation structure: lean operating index + thematic docs

**Date:** 2026-08-07 · **Status:** accepted · **Amended:** 2026-09-05,
2026-09-19, 2026-10-06, 2026-10-24

## Context

The original project spec was a single long `CLAUDE.md` (Spanish). That file was loaded into every Claude Code session, so it should carry only what must always be present; detailed reference material is better fetched on demand. The LabWin API contract lived only in a PDF, which is expensive to re-read.

## Decision

- Operating index = project one-liner, current status, non-negotiable principles, stack, language rules, working mode, doc map. Kept in Spanish (working document with Mariano). Status section updated at each increment close.
- Details split into English thematic docs: `architecture.md`, `database.md`, `labwin-api.md` (contract extracted from the PDF; PDF stays authoritative), `roadmap.md` (phases + per-increment status), `assumptions.md` (open questions with status).
- ADRs in `docs/adr/NNNN-slug.md` with this format; phase closeout summaries in `docs/phases/`.

### Amendment 2026-09-05

The index moved from `CLAUDE.md` (Claude Code convention) to `AGENTS.md` (Cursor). The `CLAUDE.md` stub and the `.claude/` tooling tree (including `skills/langfuse`) were removed. Cursor loads `AGENTS.md` and `.cursor/rules/labo.mdc` (`alwaysApply`), which must not duplicate the index. Runtime Langfuse instrumentation and WhatsApp LLMs (Haiku/Sonnet) were not changed.

### Amendment 2026-09-19

`AGENTS.md` **Estado actual** is a coarse 5–8 bullet pointer (newest first:
phase, last ADR, live gaps), not a changelog of increment essays. Those
essays live in `docs/roadmap.md`. The index also carries a kickoff map
(which files to open by ticket type). `.cursor/rules/labo.mdc` stays a
short always-on card and does not mirror Estado or the stack. Model pins
live in the index stack, not in the rule (today `claude-sonnet-5` for both
conversation and vision — ADR 0076).

### Amendment 2026-10-06

The 5–8 bullet rule did not hold: «Estado actual» grew to ~35 bullets and `AGENTS.md` to 19 KB, because the closing rule asked every change for a line there (32 of 36 commits touched it). Every agent session loads that file.

- **Changelog.** `docs/changelog.md` (English, newest first) is where each change is recorded. The old «Estado» bullets moved there, translated.
- **Closing rule.** A change adds a changelog line, ticks the roadmap and writes an ADR if the decision is not trivial (adding it to the index). `AGENTS.md` «Estado actual» changes only when the big picture does (engine, an open front, an environment). The rule is stated the same in `AGENTS.md` and `.cursor/rules/labo.mdc`.
- **Budgets.** «Estado actual» ≤ 8 bullets; `AGENTS.md` ≤ 10 KB. Checkable with `wc -c AGENTS.md`.
- **ADR index.** `docs/adr/README.md` lists every ADR as current, superseded or mostrador era. Superseded ADRs keep their header; the index holds the status.
- **Glossary and runbook.** `docs/glossary.md` maps the Spanish domain terms to code identifiers; `docs/runbook.md` holds operating recipes (staging credentials via `railway run`, golden, panel screenshots) that previously lived only in one agent's private memory.
- **Current behaviour, folded.** `docs/architecture.md` «How it works today» states the end state of the practice, coverage and closing ADR chains, written against the code; a change to one of those rules updates it in the same PR.
- **Docs close the change.** A fix or feature is not done until every doc that describes what it touched says so, in the same PR (checklist in `AGENTS.md` → Modo de trabajo).
- **Dead docs deleted.** `docs/jev-shadow-report.md` (Jev is gone) and the mostrador redesign table in the roadmap (now a paragraph; git keeps the rest).

### Amendment 2026-10-24

The project adopted the **gentle-ai** harness (ODD + Engram). `AGENTS.md` «Modo de trabajo» now states that gentle-ai governs process; where a project process rule clashes with it, gentle-ai wins. Documentation is organized in **three layers**:

- **Live truth** (kept current): `AGENTS.md`, `architecture.md`, `database.md`, `glossary.md`, `labwin-api.md`, `assumptions.md`, `runbook.md`.
- **Planning** (owned by ODD + Engram): `roadmap.md` is a coarse strategic map (done one line each, open tracks, open gaps, production blockers — no per-micro-increment status); in-flight detail lives in `odd/tasks/<feature>.md` + its Engram mirror, not duplicated in the changelog/roadmap until close.
- **History** (append-only, archivable): `changelog.md` keeps the current quarter, older entries move to `docs/changelog-archive/AAAA-Qn.md`; ADRs are limited to the **Current** set.

**ADR cleanup.** The 20 superseded and 14 mostrador-era ADRs (whose mechanism the current code replaced) were removed; their still-live copy and policy were folded into `architecture.md` «How it works today» first. `docs/adr/README.md` now lists only Current ADRs plus a note on what was removed (recoverable from git). This reverses the earlier «superseded ADRs keep their header; the index holds the status» approach — dead ADRs are now deleted, not kept.

**Closing rule, ODD-aligned.** On close (ODD step 7): changelog line + roadmap tick; `architecture.md` if a rule changed; ADR only for a real decision; Engram save. Golden still requires the user's OK because it costs credits.

## Consequences

No content was lost in the split. Contract details are now greppable markdown. Two places track status (`AGENTS.md` summary + roadmap detail) — the roadmap is the fine-grained truth; `AGENTS.md` carries only the coarse pointer. Since 2026-10-06 a third place, the changelog, records what happened; the roadmap tracks what is left.

**Amended by ADR 0109 (2026-12-16):** `labwin-api.md` (the LabWin API contract) is removed with the API; the TXT format lives in ADR 0109 and `app/domain/labwin_txt.py`.
