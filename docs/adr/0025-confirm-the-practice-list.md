# ADR 0025 — Confirmation shows the practices, not the rest of the order

**Date:** 2026-08-30 · **Status:** accepted · **Amends:** ADR 0013  
**Amended by:** ADR 0053 (`ConfirmList` also lists the settled insurer)

## Context

ADR 0013 made the write confirmation minimal: "¿Confirmo el alta?" with no
recitation. That rule was right for identity — name, stamp, diagnosis — and
wrong for the practices. The patient is about to approve a LabWin alta; they
need to see which studies will be loaded.

A scribbled line (TSH vs T3 on a FEMEBA order) is a different problem. Guessing
puts the wrong determination on the confirmed list. Omitting it silently
loads an incomplete order and the patient thinks the list is complete.

`OrderExtraction.practices` only held lines the model claimed to read.
`illegible_fields` is for named identity fields (`document_number`), not for
"I saw a renglón and could not tell which study it is." The schema could not
express an unread practice line.

## Decision

**1. The confirmation lists the practices that were read.** Same state
(`CONFIRMANDO_ALTA`), same yes/no. Name, stamp and diagnosis stay off the
message. Copy is assembled by code from the stored extraction
(`_confirmation_copy`).

**2. An unread line is reported, not guessed, and is not confirmed.** A new
`unread_practice_count` on `OrderExtraction` is how the model says "I saw N
renglones I will not name." Those lines are not in `practices`, not on the
WhatsApp list, not sent to gates or LabWin. The patient is told they are
confirmed at the mostrador.

**3. Zero readable practices is still a retake** (ADR 0024). An unread count
alone does not make a photo a read.

**4. "No" still offers sede and DNI**, not a practice editor. Correcting the
list in the chat is a later change; a wrong practice today is mostrador or
a human.

The vision model stays `claude-sonnet-4-5`. The extraction prompt is told not
to guess a dubious line and to count it instead.

## Consequences

- Stored extractions from before this field validate with
  `unread_practice_count=0`.
- Preparation (ADR 0022) still resolves only `practices`. An unread line that
  needed a longer fast is not in that calculation — the mostrador note is the
  honest remainder.
- `ge=0` on the new field made Anthropic 400 the vision call (Pydantic emits
  `"minimum": 0`). The constraint stays for parse-time validation; the wire
  schema is sanitized in `_output_format` (ADR 0026).
