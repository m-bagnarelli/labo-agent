# ADR 0049 — Drop fuzzy insurer matching

**Date:** 2026-09-21 · **Status:** accepted  
**Amends:** ADR 0008 (coverage lookup chain)  
**Does not change:** Exact match, unique/shared prefix, `match_candidate` for a
shown shortlist, photo transcription (vision still writes `insurer_name`
verbatim).

## Context

`match_insurer` ran exact → prefix → fuzzy (`difflib`, cutoff 0.75). A live
order photo transcribed **OSFE**; the sheet has no OSFE row; fuzzy scored
OSFE/OSDE at exactly 0.75 and returned a unique `entry`. Policy treated that
the same as an exact hit and settled OSDE, then wrote LabWin.

Four-letter Argentine OS acronyms that differ by one letter are different
insurers, not typos. The fuzzy step was the failure; the LLM had already
filled the extracted value.

## Decision

Delete the fuzzy step. `match_insurer` is exact (name or acronym), then
unambiguous prefix (ADR 0008). No unique hit → `None` → existing
`insurer_unknown` handoff (photo) or ask/handoff (chat/FAQ). Shared prefix
or shared acronym still yields candidates.

## Consequences

- OSFE on a photo no longer becomes OSDE.
- Typos (`osdee`, `swis medical`) no longer auto-resolve; the patient is asked
  or the thread derives.
- Prefix stays: "PAMI" still resolves to the single PAMI sheet row.
