# ADR 0040 — Insurer-only FAQ is accept yes/no, never `conditions_text`

**Date:** 2026-09-20 · **Status:** accepted · **Amends:** ADR 0036 (insurer-only
payload), ADR 0008 (FAQ quoting the conditions blob)

## Context

A LAB DEMO live turn asked “Hola atienden Swiss Medical ?”. `decide()`
resolved the coverage row and `render()` appended the full `conditions_text`
(cobertura completa, coseguros, autorización, DNI y credencial). The patient
asked whether the lab works with that insurer, not for the sheet.

ADR 0036 already stopped that dump for a named study (“¿me cubre OSDE el
ADN?”). It left insurer-only questions on `name` + the blob.

## Decision

When `AnswerFaq(kind="coverage")` has **no named study**:

1. An unambiguous sheet row → locked copy `Sí, atendemos por {name}.`
   `{name}` is the coverage-row name (principle 4). `conditions_text` is not
   in the payload and is never rendered on this path.
2. An unmatched named insurer → existing `Handoff(kind="insurer_unknown")`
   (derive). Do not invent a cold “no” and do not dump the blob.
3. Ambiguous matches → do not pick a plan (`resolve_insurer` / candidates
   stay None). Empty coverage payload asks them to name the obra social.
4. Practice-scoped FAQ (ADR 0036) is unchanged.

`Closing` may still quote `conditions_text` after an alta. That is not FAQ.

## Consequences

- “¿Atienden X?” / “¿trabajan con X?” / “¿se puede ir por X?” is a short
  accept, code-disposed. Haiku does not phrase it.
- Principle 4 applies to the **name**, not to pasting the conditions column
  into a yes/no turn.
