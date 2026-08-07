# ADR 0001 — Documentation structure: lean CLAUDE.md + thematic docs

**Date:** 2026-08-07 · **Status:** accepted

## Context

The original project spec was a single long CLAUDE.md (Spanish). CLAUDE.md is loaded into every Claude Code session, so it should carry only what must always be present; detailed reference material is better fetched on demand. The LabWin API contract lived only in a PDF, which is expensive to re-read.

## Decision

- `CLAUDE.md` = operating index: project one-liner, current status, non-negotiable principles, stack, language rules, working mode, doc map. Kept in Spanish (working document with Mariano). Status section updated at each increment close.
- Details split into English thematic docs: `architecture.md`, `database.md`, `labwin-api.md` (contract extracted from the PDF; PDF stays authoritative), `roadmap.md` (phases + per-increment status), `assumptions.md` (open questions with status).
- ADRs in `docs/adr/NNNN-slug.md` with this format; phase closeout summaries in `docs/phases/`.

## Consequences

No content was lost in the split. Contract details are now greppable markdown. Two places track status (CLAUDE.md summary + roadmap detail) — the roadmap is the fine-grained truth; CLAUDE.md carries only the coarse pointer.
