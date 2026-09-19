# ADR 0001 — Documentation structure: lean operating index + thematic docs

**Date:** 2026-08-07 · **Status:** accepted · **Amended:** 2026-09-05,
2026-09-19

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
short always-on card and does not mirror Estado or the stack. The vision
model pin (`claude-sonnet-4-5`) lives in the index stack, not in the rule.

## Consequences

No content was lost in the split. Contract details are now greppable markdown. Two places track status (`AGENTS.md` summary + roadmap detail) — the roadmap is the fine-grained truth; `AGENTS.md` carries only the coarse pointer.
