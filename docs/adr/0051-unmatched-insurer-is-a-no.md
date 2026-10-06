# ADR 0051 — Unmatched insurer is a no; ambiguous re-asks open

**Date:** 2026-09-21 · **Status:** accepted · **Amended by:** ADR 0078 (chat offers sheet rows as a WhatsApp list)  
**Amends:** ADR 0040 (unmatched FAQ was a derive), ADR 0050 (unknown asked
open and could retry)  
**Does not change:** Unique exact/prefix settle, no fuzzy (ADR 0049), no
shortlist of plan names, particular reply, unique-name OSDE row.

## Context

ADR 0050 asked for the obra social whenever the sheet had no unique row.
That mixed two cases: several rows (the patient should specify) and zero
rows (the lab does not take that insurer). Retrying the open question on
OSFE sounded like we had not heard them.

## Decision

`match_insurer` again distinguishes unique `entry`, `candidates` (two or
more rows), and `None`.

1. **Unique row → settle** (photo, chat, FAQ yes).
2. **Several rows → `AskSlot(insurer, open)`**, no names in the act. Compose
   asks them to specify; it does not list plans.
3. **No row → `AnswerFaq` `coverage_verdict=rejected`.** Compose says we do
   not work with that name (`insurer_as_written`). Do not derive, do not
   re-ask as if the slot were empty. The insurer slot stays pending so a
   later "particular" or a name we take can still land.

FAQ with no named insurer stays the empty/unknown payload (ask them to
name one). `AnswerFaq` is allowed from `EXTRACTING` so a photo of an
unknown mutual can say no without waiting for the next text turn.

## Consequences

- OSFE on a photo or in chat: "no trabajamos con OSFE", not OSDE, not a
  person, not "¿cuál es tu obra social?".
- Shared OSDE plans without a row named OSDE: one open re-ask.
- Principle 4 still applies to the **accepted** name; the rejected name is
  the patient's/order's wording, quoted in compose from the brief.
