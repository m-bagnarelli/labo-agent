# ADR 0038 — Jev Choice is message kind, not “no order”

**Date:** 2026-09-20 · **Status:** accepted  
**Amends:** ADR 0029 (Choice catalog and TypeSafe question wording), ADR 0030
(agreement is canonicalized, not same-string)  
**Does not promote:** ADR 0029 / ADR 0035 — Jev remains shadow-only

## Context

Increment 0’s Choice catalog included `estudio_sin_orden`. That label lumped
two facts: the patient wants a study, and they said they have no medical
order. Mariano’s names for the classifier were `estudio_request` /
`horarios_request` / `orden_request`. After match-before-claim (ADR 0037),
treating “no tengo orden” or a category like “análisis de sangre” as a study
type is the same mistake as writing it into the request.

Noul already asks whether they said they have no order. That is the
`has_order` slot, not a kind of message. `requests.kind`
(`order_photo` | `estudio_sin_orden`, ADR 0034) is a different catalog — the
paper — and is unchanged. Haiku `TurnIntent` is unchanged this increment
and may still emit `estudio_sin_orden`.

## Decision

**1. Choice answers “what kind of message”.** Closed catalog:

`horarios_request`, `cobertura_request`, `prep_request`, `orden_request`,
`estudio_request`, `fill_slot`, `confirm`, `human`, `out_of_scope`, `other`.

Coverage and prep stay distinct (they already were separate FAQs).
`estudio_request` is a named-study request whether or not they have an
order. `orden_request` is sending / having the order photo.

**2. `estudio_sin_orden` is not a Choice option.** “No tengo orden” is Noul
+ the has_order slot.

**3. Question wording does not teach Jev a study type.** Instructions say
the speech act of this message; they explicitly exclude “análisis de sangre”
as a kind of message and “no tengo orden” as a kind of message. Prefer
`orden_request` over `estudio_request` when they are offering the photo.

**4. Agreement maps Haiku onto Choice.** `scripts/jev_agreement.py` and
`jev.shadow`’s `agrees` canonicalize increment-0 / Haiku names:

| Haiku `TurnIntent` (still emitted) | Jev Choice |
|---|---|
| `faq_hours` | `horarios_request` |
| `faq_coverage` | `cobertura_request` |
| `faq_prep` | `prep_request` |
| `order_photo` | `orden_request` |
| `estudio_sin_orden` | `estudio_request` |
| `fill_slot`, `confirm`, `human`, `out_of_scope`, `other` | same |

The “no order” half of Haiku’s `estudio_sin_orden` is compared to Noul /
`entities.has_order`, not to Choice. The script ignores logged `agrees` and
recomputes, so increment-0 lines (`faq_hours` vs `faq_hours`) still agree.

**5. Jev stays in shadow.** Nothing in `decide()` reads the result.
Promotion still needs Mariano’s explicit go and live numbers.

## Consequences

- Shadow logs after this ADR have different Choice strings than increment 0.
  The mapping above is the compatibility layer.
- Haiku still lumps study + no-order on its own intent enum. Splitting that
  is a later interpreter ticket, not this one.
- `RequestKind.ESTUDIO_SIN_ORDEN` is untouched: that is how the paper is
  stored, not how a turn is classified.

## Alternatives considered

**Rename Haiku `TurnIntent` in the same PR.** Rejected: the interpreter
still drives `decide()`; renaming it here would mix a shadow-catalog change
with a routing change. Map at the agreement boundary instead.

**Keep `estudio_sin_orden` on Choice and add `estudio_request` beside it.**
Rejected: it would keep teaching Jev that “no order” is a kind of message.
