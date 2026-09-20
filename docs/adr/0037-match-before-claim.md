# ADR 0037 — Match-before-claim; “no order” is a slot, not a practice

**Date:** 2026-09-20 · **Status:** accepted · **Amends:** ADR 0030 (interpreter
practices), ADR 0032 (what may be captured as `practices`)

## Context

Staging live traffic (2026-09-20) had Haiku tell the patient “Hacemos análisis
de ADN” on a general-FAQ turn, then fail Nomen on the next message and derive
with `unmatched_practice`. The same thread treated “un análisis de sangre” as
a practice, and “no tengo orden” is a phrase the interpreter can put in
`practices` or use to open a sin-orden request while a slot question is
pending.

The expediente rule is: a study is only a fact after it matches the
nomenclator; “no tengo orden” fills `has_order`; a category is not a practice.
Jev stays in shadow — this increment does not promote it.

## Decision

**1. Match-before-claim.** `decide()` may let Haiku phrase `AnswerFaq(kind="general")`
only after practices named *this turn* are matched against Nomen (the same
`match_practices` / `match_nomen` the sin-orden path already uses). Matched
catalog names go in the render payload as `matched_practices`. Unmatched names
are the existing `Handoff(kind="unmatched_practice")` — no new tree. The
render prompt is forbidden from claiming we do a study unless that field is
present.

**2. “No order” is a slot.** `claimed_practice_names()` drops “no tengo orden”
/ “no tengo pedido” (and the rest of the curated negation list) so they never
become `practices`. While `pending_question` is set, order-negation only
records `has_order=false`; it does not open a new `estudio_sin_orden` request.
If the pending slot is `practices`, the desk re-asks the study name instead of
treating the phrase as a Nomen miss.

**3. Categories are not practices.** The interpreter is told that “análisis de
sangre” (and similar categories) is not a named study. Code strips the same
phrases on capture and on every Nomen path, so a leaky Haiku read cannot land
on the paper or justify a catalog claim.

## Consequences

- A patient who names ADN (not in this tenant’s Nomen) is derived with the
  unmatched-practice copy, never told “lo hacemos” first.
- A patient who answers a pending question with “No tengo orden” keeps that
  thread; `has_order` is false; no second pedido.
- A patient who says “análisis de sangre” gets orientation, not a claimed
  practice and not a Nomen miss.
- Jev shadow, the request table, and the collapsed FSM are unchanged.
