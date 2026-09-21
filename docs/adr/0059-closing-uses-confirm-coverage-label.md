# ADR 0059 — Closing uses the confirm coverage label

**Date:** 2026-09-21 · **Status:** accepted  
**Amends:** ADR 0053 (particular is `particular`, not `PARTICULAR`); ADR 0054
(closing says coverage by name)

## Context

The alta confirmation listed «particular». The closing brief received the
sheet token `PARTICULAR` from `order_coverage.name`, and compose copied it
in capitals.

## Decision

Both closing paths set `coverage_name` from `_confirm_insurer_label()`, the
same patient-facing label as `ConfirmList`. Compose writes that string as
given. Sheet conditions, authorization, and validity days still come from
`order_coverage`.

## Consequences

- A particular alta says «Cobertura particular.» on the confirmation and on
  the closing.
- A named insurer still uses the sheet name on both lines.
