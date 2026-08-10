# ADR 0010 — Staged post-order flow (F2.5)

**Date:** 2026-08-10 · **Status:** accepted

## Context

F2.2 informed the patient about an interpreted order by **reciting the whole
read** (patient, DNI, practices, coverage) and immediately handing off. Mariano
asked for two changes: the agent should sound like an Argentine laboratory
admin (natural, professional, no emojis, no chatbot effusiveness), and after
interpreting the order it should **follow the patient's flow** instead of
dumping the data back — a human admin never reads a patient their own order
back.

He also fixed the scope: no LabWin writes in F2 (F3 does the intake), a
particular patient is handed off so a person gives the prices, LabWin only
confirms patient existence (never fills missing fields), and the sede is asked
only when the conversation does not already know it.

## Decisions

**1. The post-extraction flow is a deterministic chain, one step per message:**

```
coverage (match | ask) → sede (if undefined) → dni (if the order lacks it,
validated against LabWin) → closing "acercate a [sede]"
```

Each step asks only what is missing to move forward; every answer has up to
`MAX_ATTEMPTS = 2` tries before `DERIVADO_HUMANO`. The LLM never decides a
transition — vision extracts, Haiku converses, code routes (`_decide` +
`_advance_flow` in `app/services/inbound.py`). The whole chain is plain
functions + `conversations.context` (`pending_question`, `order_coverage`,
`order_sede_id`, `order_document_number`, attempt counters), so each branch is
unit-testable in isolation.

**2. The patient is never read the order back.** The interpreted data lives in
`orders.extraction` and conversation context — it serves the operator and the
F3 intake, not the closing message. The closing says only what the patient
needs: sede, coverage conditions quoted verbatim from the sheet, and how to
proceed.

**3. LabWin reads are best-effort in F2.** `LabWinProvider.find_patient`
confirms existence (anti-duplicate); on error/unreachable the flow records
`order_patient_status: "unavailable"` and continues — an infra gap must never
block the patient (assumption #1). F3 will make the lookup mandatory before any
write.

**4. The closing is not a confirmation state.** F2 ends the order flow back in
`CONSULTA_GENERAL` (the order is *prepared*, not loaded — `CONFIRMADA` is F3).
FSM gains `CONFIRMACION_PACIENTE → CONSULTA_GENERAL`.

**5. Copy is fixed, rioplatense, sober.** Every patient-facing string is a
module constant; the LLM only writes free-form replies under the hardened
system prompt. No emojis anywhere (F2.3).

## Consequences

- Patient UX is predictable: at most one question per message, always followed
  by progress or a handoff.
- Tests cover each branch deterministically (14 flow tests with fake
  extraction/knowledge/lookup + real DB).
- F3 builds on the same chain: `CONFIRMACION_PACIENTE` becomes the real
  confirmation step and `CARGANDO_LABWIN`/`CONFIRMADA` the POST outcome.
- Known accepted gap (documented in roadmap): process death between the ack and
  the extraction outcome leaves an ack without a result — F3 moves the pipeline
  behind the durable outbox.
