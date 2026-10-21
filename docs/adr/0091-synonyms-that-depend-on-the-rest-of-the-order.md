# ADR 0091 — Synonyms that depend on the rest of the order

**Date:** 2026-10-21 · **Status:** accepted
**Amends:** ADR 0071 (the matcher never picks among several) and ADR 0079 (a remembered study can be several
practices) · **Does not change:** the order of `resolve_nomen`'s steps, `covered_by`, studies named in chat

## Context

«TG» alone on an order is two studies in this laboratory's world: triglycerides (TGL) or thyroglobulin (TIR). The
matcher never guesses (ADR 0071), so every order with «TG» went to an operator: 9 of 132 real orders read in bulk
(roadmap «Study synonyms»), the most frequent reason after microbiology.

The laboratory's biochemist answered on the validation page (2026-10-20): «what is certain is that if TG comes in an
order that also has HDL, LDL or total cholesterol, it is TGL». All 9 orders had a lipid profile next to it.

That is not a synonym (it does not always hold) and not `covered_by` (TGL is not on the order). It is a synonym with a
condition on the rest of the order. Mariano chose (2026-10-20) to keep it as data per laboratory, editable like any
synonym, over a rule in code: the abbreviations are this laboratory's LabWin codes, and other context-dependent acronyms
the laboratory flagged (PCR, HCG, TP…) may get the same treatment.

## Decision

1. **`practice_aliases.requires_any`** (JSONB list of `Abrev`, nullable). Null — every existing row — means always. A
   key is either plain or conditional: the `(tenant, name_key)` key stays unique.
2. **The matcher reads them after the order's own matches.** `check_practices` runs every line as before (remembered
   studies, abbreviation, name…, then `covered_by`). Then a line still `unknown` or `ambiguous` whose `alias_key` has a
   conditional synonym resolves to its practices when the order matched at least one of `requires_any` on its own. Only
   first-pass matches count, so one conditional synonym never unlocks another; every practice must still be in Nomen,
   as for any remembered study. Without the condition the line stays open and goes to a person, as before.
3. **Both gates see it.** `GateTables.context_aliases` (loaded with the plain synonyms, same 10-minute cache) reaches
   the read of an order photo (`DeskEngine`) and the write gates (`run_gates`), so an order that passes on read does
   not block before the alta. What an operator chose for a request beats it there too.
4. **An operator's choice makes it unconditional.** «Usar siempre esta» and a synonym added from the panel write
   `requires_any = null`: if the laboratory decides «TG» is always TIR, the condition goes away with the choice.
5. **Studies named in chat are out of scope.** `match_practices` reads only plain synonyms: a patient typing «TG» in
   chat has no order around it.
6. **Loaded from the CSV.** An optional `si_pide` column in the synonyms CSV, abbreviations joined by `+`, checked
   against the catalog like `abrevs` («TG;TGL;…;COL+HDR+HDL+LDL»). `scripts.order_eval` reads it too and labels those
   lines «Sinónimo según el resto de la orden».

## Consequences

- On the three batches of real orders, re-scored offline: 7 more orders go on alone (L1-07, 127620, 133750, 136399,
  141872, 116340, 130375); 123317 and 132901 resolve «TG» but still need a person for other lines. No other line
  changes.
- «TG» lists both HDR and HDL as conditions until the biochemist says which HDL is routine.
- The panel shows the condition («Solo si la orden también pide COL, HDR, HDL o LDL») under the synonym in
  «Sinónimos» and in a practice's side sheet, and an admin sets or changes it in «Agregar sinónimo» / «Editar»
  (increment 2, 2026-10-21). Saving replaces the synonym, condition included; an empty condition makes it plain.
