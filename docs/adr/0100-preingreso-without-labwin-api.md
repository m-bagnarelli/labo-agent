# ADR 0100 — Preingreso mode: a laboratory without LabWin's API

**Date:** 2026-10-24 · **Status:** accepted (implemented)
**Amends:** ADR 0018 (the write/gate behavior now also keys on a per-tenant flag, not only `DRY_RUN`) ·
**Does not change:** how a lab *with* the API writes and validates (live LabWin tables, ADR 0012/0018), the matcher
(ADR 0068/0071/0079), the Finalizar outcomes (ADR 0065)

## Context

The agent's job ends by loading the order in LabWin over its REST API. But the first production laboratory
(`dralorenzatti`) runs LabWin **without the API module**, and other prospects are in the same position. For those
laboratories the bot must not read or write LabWin at all: it does the «preingreso» — interprets the order, verifies
coverage, gathers the data — and reception loads the order in LabWin by hand with everything the agent collected.

Today the only switch is the process-wide `DRY_RUN` (ADR 0018), which moves two things together: it suppresses external
writes **and** turns the gates report-only. That flag cannot express «this laboratory has no API» (it is per-process, not
per-laboratory), and it hides a bug: with `DRY_RUN=true` and nothing written, `process_write` still closes with «Listo, tu
orden quedó registrada» and sends the conversation to `DONE` with no staff signal (external audit 2026-10, CRITICAL #1).
In production (`DRY_RUN=true` by default) that is a patient told a lie.

Validation is not the obstacle. The gates (`services/gates.py`) are pure functions over three tables (`Nomen`, `ObraSoc`,
`Medicos`); they never call LabWin themselves. Only the *source* of those tables is LabWin today (`services/labwin_tables.py`
via the API, with the imported catalog replacing `Nomen` only against the mock).

## Decision

1. **Per-tenant mode.** `tenants*.json` gains `has_labwin_api` (default `true`, so existing configs and staging are
   unchanged). `dralorenzatti` is `false` in production.

2. **The write keys on the lab, not only `DRY_RUN`.** `Tenant.will_write(dry_run) = has_labwin_api and not dry_run`.
   When it is false nothing is written to LabWin — whether because the lab has no API or because `DRY_RUN` suppresses the
   write. This folds the audit's CRITICAL #1 fix into the feature: «quedó registrada» is said only when a real protocol
   came back.

3. **Same validation, source by mode.** The gate logic is identical in both modes; only the table source differs:
   - **has API:** the live LabWin tables over the API (ADR 0018's guarantee intact — the write is validated against the
     nomenclator LabWin must accept, which drifts from any import).
   - **no API:** `GateTables` built from Postgres (the imported catalog as `Nomen`, `ObraSoc` synthesized from the
     Postgres coverage config, `Medicos` best-effort/empty), with no HTTP read. A human re-keys the order, so a stale
     snapshot is acceptable; validation is for a complete preingreso, not for a machine write LabWin must accept.

4. **Preingreso closing, no protocol.** When `will_write` is false the patient hears, verbatim:
   «Listo, ya tomé todos los datos de tu pedido. Cuando te acerques a {sede}, en recepción lo terminan de cargar y te
   hacen los estudios.» The usual bullets (estudios, cobertura, sede, horario) follow; there is **no Protocolo line**, and
   nothing is re-sent to the patient when reception later enters the protocol.

5. **Manual-intake queue.** The case routes to a panel group «Para cargar en LabWin», and reception closes each with the
   existing «Finalizar → cargada a mano + protocolo» (`CaseOutcome.LOADED_BY_HAND`, ADR 0065).

## Consequences

- `DRY_RUN` stays the dev/safety switch; it no longer decides the patient-facing closing alone.
- A laboratory can go live without the API module: Postgres is its nomenclator and coverage source, and reception owns the
  LabWin write.
- When a laboratory later gets the API, flipping `has_labwin_api` to `true` restores the full write path with no code
  change.

## Amendment 2026-10-26 — no summary to confirm without the API

Mariano: without the API the patient confirms nothing; at most the laboratory's operator checks the studies. Once the
request is complete and the gates pass, `complete_request` sets it `WRITING` and enqueues the write, whose preingreso
branch (decision 4) sends the closing: no «¿Confirmás el alta?», no «Quiero cambiar algo». The delayed notice is
«Estoy terminando de preparar tu pedido. Te aviso en un momento.» rather than «estoy registrando la orden». The
conversation FSM gains `INICIO`/`COLLECTING`/`EXTRACTING`/`DONE` → `WRITING`; for a laboratory with the API the only way
to `WRITING` is still `confirm_order` and its guards, so its confirmation is unchanged.

## Amendment 2026-10-26 — no DNI asked without the API

The DNI is the `HClin` `POST /Pacientes` sends; without the API there is no write and reception identifies the patient
at the desk. Mariano asked to stop asking for it there: an order no longer waits for the DNI
(`IntakeForm.require_dni(has_labwin_api)`, set on load like the sole sede, and kept on the request row as the optional
`slots._dni_waived` so any reload sees it; absent means required, so older rows keep requiring it), and the order-read
note tells the model not to ask. A DNI the order carries is still read and kept for reception. With the API the DNI is
still required.

## Amendment 2026-10-26 — no insurer code needed without the API

Decision 3 kept the gate logic identical in both modes, and one gate only makes sense for a write: a coverage row without
a LabWin code (`labwin_code`, else `mutual_code`) was critical, because the code is the `Mutual` number `POST /Pacientes`
sends. For production `dralorenzatti` (no API; 10 of the 11 rows on its staging list have no code) that would hand off
nearly every preingreso with an insurer. Staging `dralorenzatti` now mirrors production (`has_labwin_api: false` in
`tenants.staging.json`), so the preingreso is tried there as the laboratory will run it; `labdemo` keeps the API path
against `mock_labwin`. Without the API nothing is written and reception picks the insurer in LabWin by hand, so the check is skipped
there (`run_gates(needs_insurer_code=False)`), and the coverage panel reports such a row as `not_needed` instead of
warning that its orders hand off. Every other gate (studies, photo order) still applies in both modes. With the API the
missing code still hands off: Mariano asked to drop it for every laboratory and kept it after seeing that it would
write a protocol with no insurer into the laboratory's real system (principle 2).

**Amended by ADR 0109 (2026-12-16):** preingreso is every laboratory's flow. `has_labwin_api`, the API write and
`WRITES_PAUSED` are removed; the gate tables come from Postgres for every laboratory; no summary to confirm and no DNI.
The order is queued for the sede's InterChg TXT, which an operator generates and the laboratory imports. An insurer
without a LabWin code no longer stops the conversation for anyone: the export holds that order until the code exists.
