# ADR 0065 — The operator finalizes a handed-off case

**Date:** 2026-09-23 · **Status:** accepted · **Roadmap:** T6 / D3  
**Amends:** ADR 0035 (operator exits from `DERIVADO_HUMANO`), ADR 0017 (FSM transitions)

## Context

`DERIVADO_HUMANO` silences the agent until an operator acts. The only exit
was take + return control, which lands on `INICIO` and records nothing: the
order stayed `extracted`, and a failed LabWin write kept marking the case
"Cargar el alta a mano" with no trace that someone had already done it,
who, or when (ADR 0020 — "whoever takes control finishes it").

## Decision

1. **«Finalizar» in the panel**, available in `DERIVADO_HUMANO` and
   `CONTROLADO_POR_HUMANO` (`POST /admin/conversations/{id}/finalize`; 409
   from any other state, which also absorbs a double click). The operator
   picks one outcome:
   - `loaded_by_hand` + protocol: the operator loaded the order in LabWin.
     The handed-off request's order goes to `loaded` with `labwin_numero` =
     protocol; the conversation goes to `DONE`.
   - `resolved_without_alta`: handled without an alta. Conversation → `INICIO`.
   - `discarded`: spam, a test, a patient who never came back. → `INICIO`.
2. **The case is the handed-off request**, never "the latest order": the
   open request if an operator took the thread mid-flow (closed as `DONE`
   for a hand-loaded order, `HUMAN` otherwise, so the agent does not resume
   it), else the latest `HUMAN` request not already finalized. A derive from
   general chat has none; the close is still recorded, with no order touched.
3. **Recorded in `case_resolutions`** (keyed by conversation, one row per
   close): outcome, protocol, request, order, `operator_id` (null for the
   break-glass bearer), `from_state`. The dossier shows the latest one.
4. **Nothing to LabWin, nothing to `labwin_writes`, nothing to the patient.**
   The operator loaded the order themselves; `labwin_writes` audits the
   agent's writes only. The operator writes to the patient if needed
   (decision 2026-09-23 — no closing template).
5. **FSM:** `DERIVADO_HUMANO → DONE` is added to `VALID_TRANSITIONS`, used
   only by a hand-loaded close.
6. Finalizar marks pending inbound as handled and bumps
   `conversations.version`, so a turn queued or in flight replies to nothing.
7. **Not while the LabWin write is in flight.** An open request in `WRITING`
   returns 409: the write would land after the close, overwrite the order and
   message the patient. Its outcome reaches the operator (the thread is
   theirs); they finalize after.

## Consequences

- Finalized cases leave the "Necesitan persona" / "Cargar el alta a mano"
  groups. `loaded_by_hand` lands in "Confirmadas"; the other two land in
  "En curso" (hint "Siguen con el flujo"), like a returned thread today.
- The protocol is not verified against LabWin; it is what the operator typed.
- The next message after a close starts a normal turn from general chat.
- No watchdog: a derived case with nobody watching the panel stays silent
  (roadmap T7, not in scope).

## Amendment (2026-10-20): a finalized case is «Cerrada» in the queue

«Resuelto sin alta» and «Descartado» still land in INICIO (general chat, nothing open), but the queue no longer counts
them as «En curso». `GET /admin/conversations` returns `closed_at`: when the case ended — an alta (DONE, since
`state_changed_at`) or the latest resolution while in INICIO — as long as the patient has not written since. The group
«Confirmadas» becomes «Cerradas» (`group=closed`, was `done`) and holds both; a message from the patient moves the
conversation back to «En curso». The thread badge reads «Cerrada» for a finalized case without an alta. Follows the
help-desk norm (solved / closed until the customer replies). Case expiry by inactivity is a separate step.

