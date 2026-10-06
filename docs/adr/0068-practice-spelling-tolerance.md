# ADR 0068 — Practice names tolerate patient spelling

**Date:** 2026-10-02 · **Status:** accepted · **Roadmap:** Open gaps  
**Amends:** `services/gates.match_nomen` (ADR 0037 rules: exact abbreviation, exact name, unique substring)  
**Amended by:** ADR 0070 (an order's studies are checked against Nomen when the photo is read, not only in `complete_request`), ADR 0071 (ambiguous is its own outcome with candidates; no substring rule), ADR 0074 («por» and «con» are filler words)  
**Does not change:** ambiguity is unknown (never guess a code), categories are not studies (ADR 0037), the photo is authoritative for practices with an order

## Context

A staging conversation (2026-10-02) asked «¿realizan hepatograma y análisis de
orina completo?». Two failures:

1. The model answered «Sí, hacemos esos estudios» with no tool call. The
   prompt forbids it, but no tool could answer the question: `record_practices`
   writes and is only for the sin-orden path, `lookup_coverage` required an
   insurer.
2. «orina completo» did not match `ORINA COMPLETA`: `match_nomen` only knew
   exact abbreviation, exact name and a unique substring. Patients also write
   «epatograma», «glusemia», «urocultibo».

## Decision

Three tiers, all deterministic:

1. **Spelling key, accepted silently (chat and photo).** `spelling_key` folds
   a name to how it sounds in Rioplatense Spanish — silent h, b/v, c/s/z
   before e/i, qu/k, ll/y, doubled letters, a/e/o and plural endings, filler
   words («análisis de», «estudio de»). Words of ≤3 letters or with digits are
   kept as written (HDL/LDL, LH/FSH, T3/T4 must not collide). A practice whose
   key equals exactly one Nomen row's key matches it, after exact abbreviation
   and exact name and before the substring rule. Two rows with the same key →
   unknown. Mariano chose silent acceptance: asking «¿te referís a
   hepatograma?» to someone who wrote «epatograma» sounds like a robot.
2. **Typo suggestion, confirmed by the patient (chat only).**
   `validators.suggest_practice`: optimal-string-alignment distance on keys
   (whole name and its leading words), absolute budget — no suggestion under
   5 letters, 1 edit up to 8, 2 above — and the best row strictly closer than
   any other. It is a question, never a match: tools return `did_you_mean`,
   the model asks, and a «sí» re-records with the nomenclator name. A
   suggestion-only miss does not spend the `practices` attempt budget. The
   gates (`run_gates`) never see suggestions: a photo has no one to ask.
3. **Otherwise unknown,** as before.

`lookup_coverage` takes `insurer: null` to answer «¿hacen X?» from Nomen
alone (records nothing; an unreadable nomenclator is `nomenclator_unavailable`
with a hand_off hint, never «not known»). The prompt names this lookup as the
step before saying we do a study.

The confirmation summary lists each study by its Nomen name when the gates
resolved it (as written otherwise), so a forgiven spelling is visible to the
patient before the alta.

## Consequences

- No new dependency (stdlib `re`, a small edit-distance function).
- Synonyms are out of scope: «azúcar» → glucemia, «colesterol bueno» → HDL,
  «análisis de orina» → orina completa (ambiguous today against
  MICROALBUMINURIA … EN ORINA) need a per-tenant alias table.
- The real nomenclator's names are unknown (assumption #3); key collisions
  there resolve to unknown, which is the safe side.
