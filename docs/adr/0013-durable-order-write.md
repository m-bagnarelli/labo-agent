# ADR 0013 — Durable order write (patient confirmation → POST /Pacientes → audit)

**Date:** 2026-08-12 · **Status:** accepted

## Context

F3 must create orders in LabWin (`POST /Pacientes`). The contract treats the
create as **non-idempotent** (docs/labwin-api.md), and AGENTS.md principle 2 demands a
patient confirmation before any write plus an audit of every write request
(`labwin_writes`). F2/F3.1 already established the durable-outbox pattern for
slow effects (ADR 0011) and the pre-write gates (ADR 0012).

Mariano's calls (2026-08-12): the confirmation is **minimal** — the patient is
not asked to correct anything nor is the order recited back; just a short
"¿Confirmo el alta?" after interpreting it. In `DRY_RUN` the closing goes out
with no protocol number (nothing was written).

## Decisions

**1. A confirmation step replaces the F2 read-only closing when the write path
is wired.** Once coverage + sede + dni are settled, the flow asks
`ORDER_CONFIRM_ASK` (state `CONFIRMACION_PACIENTE`, discriminated by
`pending_question="confirmar"`, the same mechanism `VERIFICANDO_COBERTURA`
uses). "Sí" enqueues the durable `labwin_create_order` outbox item and moves to
`CARGANDO_LABWIN`; "no" or two unclear answers derive to a human. With
`write_order` unset (test/dev) the flow keeps the F2 closing untouched.

**2. The write is a durable outbox item, ADR 0011 shape.** `process_labwin_create`
runs outside the claim transaction: it loads the stored order + conversation,
builds the intake payload (`app/services/intake.py`, pure), executes the write
(or logs it in dry-run), then applies the outcome atomically — `labwin_writes`
audit row, `orders.labwin_numero`/`sucursal` + status, FSM → `CONFIRMADA`,
patient-facing reply, and the item marked done.

**3. No blind retry; verify-then-create.** `LabWinProvider.create_order_if_missing`
first queries the most recent protocol for the patient (TipoDoc 0 + HClin)
within a short window; if a previous attempt landed it reuses that numero
instead of creating a duplicate (AGENTS.md principle 5). A retryable LabWin error with
attempts remaining re-raises so the outbox backs off and retries; any permanent
failure, or the last attempt, derives to a human with a fixed message.

**4. `DRY_RUN` logs, never writes.** With `dry_run` true the POST is not
executed; the audit row records `status="dry_run"` with the payload that would
have been sent, the order moves to `CONFIRMED` (not `LOADED`), and the closing
goes out without a protocol number.

**5. The audit row is inserted in the same transaction as the outcome**, before
the operator-takeover check: the external write already happened (or was
dry-run logged), so it is recorded even if a human took control meanwhile —
only the reply is discarded. The audit's `sede_id` resolves the config slug to
the DB `sedes.id` via `TenantRepository.get_sede`.

## Consequences

- F3 exit criteria become reachable: zero writes without patient confirmation,
  zero duplicates under webhook/outbox retries, full audit.
- Behavior change vs F2: with the write wired, the read-only "acercate" closing
  only happens in dry-run or when `write_order` is unset.
- The intake payload maps `Sexo`-less demographics (not extracted from the
  photo) and `TrajoMuestra="0"` (the patient comes to the lab later); both are
  documented in `app/services/intake.py` and flagged as assumptions if the real
  API requires them.
