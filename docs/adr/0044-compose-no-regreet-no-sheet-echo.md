# ADR 0044 — Compose must not re-greet mid-thread or echo sheet text

**Date:** 2026-09-21 · **Status:** accepted  
**Amended by:** ADR 0052 (open sede ask appends inherited address/hours); ADR 0054 (closing is a registered order, never a turno)  
**Amends:** ADR 0043 (`compose_reply` writes the WhatsApp line from a `ReplyBrief`)  
**Does not promote:** Jev remains shadow-only. FSM table, LabWin writes, and gates are unchanged. `render()` still has no patient-sentence templates.

## Context

ADR 0043 moved wording to Haiku `compose_reply`. Two live LAB DEMO turns after
the alta-by-photo path (protocol 990003) showed leftover template habits the
prompt did not forbid:

1. After the photo ack, the sede ask opened with `Hola, ¿en qué sede…?`.
   Code only asked for a sede. Extraction outcome passes empty history, so
   the model treated the second desk WhatsApp as a first touch.
2. Closing listed sheet conditions / prep / hours twice: compose copied
   `cite_verbatim` (e.g. `*Solicite presupuesto con un asesor*`) and
   `render()` appended the same strings.

`must_not_claim` already listed `cite_verbatim`, but `as_facts_json()` still
sent the inherited blobs in the user turn. The model copied what it saw.

## Decision

**1. `first_touch` is a brief flag.** True only for the first desk WhatsApp
of an INICIO **text** thread (no assistant line in history yet). Photo ack,
extraction outcome, write outcome, and any later INICIO turn are
continuations. When it is false, `must_not_claim` includes `re_greet`. The
compose prompt: greet only if `first_touch` is true; otherwise continue,
no `Hola` / `Buenas`.

**2. Compose never sees inherited sheet text.** `as_facts_json()` sends
`cite_verbatim: true` (flag only) and hours rows as sede names, not windows.
`render()` still appends the real blobs. If the flag is set: write protocol
/ sede / validity (or sede and day on an hours FAQ, or the coverage yes/no)
and stop. Do not echo conditions, prep, or hours.

**3. Prompt + flags, not templates.** No patient-sentence templates return
to `render()`. No FSM, LabWin, or Jev change.

## Consequences

- Mid-thread slot asks no longer re-greet because the brief says not to,
  even when inbound passes empty history on extraction/write outcome.
- Closing and hours/prep quotes cannot be duplicated: the model does not
  receive the strings code will paste.
- First INICIO text greets once with the locked line «Hola, gracias por
  comunicarte con {tenant.name}. ¿En qué te ayudamos?» (then the answer if
  they already asked). `/reset` starts a new first touch.
