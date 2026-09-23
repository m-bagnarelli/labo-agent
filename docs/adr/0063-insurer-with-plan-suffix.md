# ADR 0063 — An insurer written with its plan matches the sheet row

**Date:** 2026-09-23 · **Status:** accepted  
**Amends:** ADR 0049 (insurer match: exact + prefix, no fuzzy)

## Context

Orders and patients write the plan next to the insurer: "OSDE 210",
"Swiss Medical SMG20". The sheet has one row per insurer (`OSDE`,
`SWISS MEDICAL`). Exact and prefix matching only covered the reverse case
(what was written is the start of a sheet name), so a readable order came
back as "we don't recognise that insurer" and the patient was asked again.

## Decision

After exact and prefix, `match_insurer` accepts a query that starts with a
sheet name or acronym followed by a space and anything else. The longest
matching name wins ("OSDE BINARIO 410" → OSDE BINARIO over OSDE); a tie
between rows is ambiguous and re-asked openly (ADR 0050). Names shorter
than three characters never match this way. Still no fuzzy matching: a
typo or a glued plan ("OSDE210") does not match.

## Consequences

- Orders with a plan suffix fill the insurer from the photo.
- The plan itself is not stored; the sheet has no per-plan rows today.
