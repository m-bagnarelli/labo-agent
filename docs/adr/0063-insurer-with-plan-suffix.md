# ADR 0063 — An insurer written with its plan matches the sheet row

**Date:** 2026-09-23 · **Status:** accepted  
**Amends:** ADR 0049 (insurer match: exact + prefix, no fuzzy)  
**Amended by:** amendment 2026-10-19 below (a leading «Obra social» / «O.S.» / «OS»)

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

## Amendment 2026-10-19 — a leading «Obra social» / «O.S.» / «OS»

**Context.** In the second bulk read of real orders (`scripts.order_eval`, 50
recent orders), «OBRA SOCIAL LUIS PASTEUR» and «OS PODER JUDICIAL DE LA
NACION» matched nothing, though the sheet has those rows with acronyms LUIS
PASTEUR and PODER JUDICIAL: the generic words in front broke exact, prefix
and name + plan alike.

**Decision.** When steps 1–3 match nothing and the text starts with «obra
social», «o.s.» or «os», `match_insurer` runs the same three steps on the
rest. Text that matches today is untouched (the retry only runs on no match);
still no fuzzy step. Photo and chat share it (the chat calls `match_insurer`
first).

**Consequences.** Checked against staging's 87-row sheet: every row's name
and acronym still match their own row. Real orders that now match: the two
above.
