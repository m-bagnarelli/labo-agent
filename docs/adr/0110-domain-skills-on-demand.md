# ADR 0110 — Domain skills loaded on demand

**Date:** 2026-12-21 · **Status:** accepted
**Builds on:** ADR 0061 (tools engine), ADR 0107 (home visits)

## Context

The home-visit procedure was a constant appended to the system prompt of every laboratory with an active agenda, read
on every turn although most conversations never ask for one. Each new procedure would grow the same prompt.

## Decision

1. **A procedure is a folder in `app/skills`** in the Agent Skills format: `SKILL.md` (name, description, version,
   steps) and optional `references/`.
2. **The prompt carries only the name and description.** The model calls `load_skill` for the body, and for a
   resource only if it needs it. The first load of a turn does not use up one of the turn's steps.
3. **Once the request is a home visit, code puts the procedure in the prompt.** Tool results do not outlive a turn, so
   the model would otherwise load it again on each one.
4. **A skill grants nothing.** Which skills a laboratory has comes from its configuration; which tools exist and what
   they accept stays in `DeskTools`.
5. **The transcript records the skill and its version**, never its text.

## Consequences

- A laboratory without home visits gets exactly the prompt and tools it had.
- Loading costs one more model call in the turn that first needs it.
