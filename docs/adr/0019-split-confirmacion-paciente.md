# ADR 0019 — One state per question: splitting `CONFIRMACION_PACIENTE`

**Date:** 2026-08-22 · **Status:** accepted

## Context

Mariano had lost track of what the agent does — the definitions moved between
F1 and F3 and no single place described the flow. Building a generated flow
map at the time surfaced why reading the code did not recover it:

`CONFIRMACION_PACIENTE` answered **two different questions** — "which branch do
you attend?" and "shall I register the order?" — and the only thing telling
them apart was `context["pending_question"]`. The FSM could not be read on its
own; you had to hold the context dict in your head alongside it.

The order the flow really asks in compounds this: sede first, then DNI, then
the confirmation. So `PIDIENDO_DATOS` comes *after* `CONFIRMACION_PACIENTE`,
which the names actively contradict.

## Decisions

**1. Two states, one question each.** `ELIGIENDO_SEDE` and `CONFIRMANDO_ALTA`.
`_decide_confirmacion_text` splits into `_decide_sede_text` and the existing
`_decide_confirmation_text`, and the `if pending_question == "confirmar"`
dispatch at the top disappears — the state does that job now.

**2. A third state, `CORRIGIENDO_DATOS`** (see ADR 0020): saying no to the
confirmation leads somewhere, and that somewhere is its own state rather than
another `pending_question` on `CONFIRMANDO_ALTA` — which would be the thing
this ADR just undid.

**3. Both halves are declared from `EXTRAYENDO` and `VERIFICANDO_COBERTURA`.**
This is the part that nearly went wrong. Nothing clears `order_sede_id` and
`order_document_number` when an order closes (roadmap T9), so a returning
patient's second photo finds both already in context, `_advance_flow` skips
sede *and* DNI, and the chain lands straight on the confirmation. Declaring
only `EXTRAYENDO → ELIGIENDO_SEDE` would have derived that patient — the
ADR 0017 bug class, reintroduced by the tidying-up after it.

**4. The migration reads `pending_question`, it does not map blindly.** A row
in the old state is waiting on the sede *or* on the confirmation, and that
value is the same discriminator the old code used. Rows with neither go to
`ELIGIENDO_SEDE`: the earlier step, so the worst case is a patient asked again
which sede they attend, never one asked to confirm a write whose data was never
gathered.

## Consequences

- **No behaviour changed.** The exporter counted 47 leaves and 24 derivations
  before and after; states went 13 → 14 and edges 47 → 53. That equality is the
  evidence this was a refactor.
- **`pending_question` has no readers left** — 17 writes, zero reads. It stays
  as a debugging breadcrumb (and the migration's downgrade reads it), with a
  comment in `app/domain/conversation.py` warning not to treat it as deciding
  anything. Removing it is a separate call.
- **The generated flow map's figure had to change in the same commit.** It
  claimed "un mismo estado responde dos preguntas distintas", which stopped
  being true. That caption was the one hand-written part of a generated page,
  so nothing would have flagged it. (The HTML map tooling was later removed.)
- The remaining surprise — sede is asked before the DNI — is now the only thing
  about the order the reader has to know from outside the state names.
