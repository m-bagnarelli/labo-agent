# ADR 0053 — ConfirmList includes the settled insurer

**Date:** 2026-09-21 · **Status:** accepted  
**Amended by:** ADR 0059 (closing uses this same label)  
**Amends:** ADR 0025 (confirmation listed practices, sede, DNI last 4)  
**Does not change:** What stays off the bubble (name, stamp, diagnosis),
unread-practice handling, FSM, LabWin writes.

## Context

The alta confirmation showed practices, sede, and DNI last 4. The obra
social was already settled before `READY` (`order_coverage` / particular)
but the patient did not see it before saying yes.

## Decision

`ConfirmList` carries `insurer`: the coverage-sheet entry name, or
`particular` when they pay out of pocket. Compose lists it with the other
facts. It does not invent a name if the field is missing. Identity fields
stay off the act.

## Consequences

- OSDE (or whichever unique row settled) appears on the yes/no line.
- Particular is labeled `particular`, not the machine token `PARTICULAR`.
