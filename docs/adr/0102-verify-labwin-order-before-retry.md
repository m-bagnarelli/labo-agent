# ADR 0102 — Verify the same LabWin order before retrying

**Date:** 2026-10-24 · **Status:** accepted (implemented)
**Amends:** ADR 0018 (a retry may no longer reuse any recent protocol for the patient) ·
**Does not change:** first-attempt writes, patient confirmation, pre-write gates, or LabWin's non-idempotent POST contract

## Context

`POST /Pacientes` is treated as non-idempotent because LabWin documents no idempotency key. If a connection fails after LabWin accepts the POST, the outbox must not blindly create again. ADR 0018 verified a retry by asking whether the patient had any recent protocol and reused the largest `Numero`. That could silently confirm an unrelated order instead of the one the patient approved.

The external audit's CRITICAL #2 found additional gaps: the POST omitted `TipoDoc` even though the verification query filtered on DNI type `"0"`; the query did not require `State: "Ok"`; and `mock_labwin` assigned an old fixed date, so the retry window never exercised reuse.

The API returns protocols with nested `Determinaciones`, but it has no write idempotency key. Its published create example does not show `TipoDoc`; acceptance of that field by a real LabWin remains an open assumption (see `docs/assumptions.md` #2).

## Decision

1. **Keep the write and lookup identity aligned.** The DNI order payload sends `TipoDoc: "0"` alongside `HClin`; retry verification queries that same pair within the existing bounded date window.
2. **Require a successful read envelope.** A verification response must have `State: "Ok"` and a well-formed `RecordSet`. A failed or malformed read is not evidence that the earlier POST did not land.
3. **Reuse only one exact candidate.** A candidate must match `TipoDoc`, `HClin`, and the complete set of determination abbreviations in the pending order. Reuse is allowed only when exactly one candidate matches. No match, multiple matches, incomplete evidence, or a malformed candidate raises `LabWinError`; the write path marks the order failed and hands the case to a person. It does not send another POST.
4. **Keep retries safe under transient read failures.** A retryable HTTP read failure may cause the outbox to try verification again, but verification never falls through to POST. If verification cannot establish one candidate, the write is handed off.
5. **Make the mock exercise the real window.** New mock protocols use the current UTC date, so a write can be found by the same bounded retry query immediately after creation.

## Consequences

- A recent protocol with different practices can no longer be reported as this order, and an inconclusive verification can no longer cause another potentially duplicate POST.
- More uncertain retries go to reception instead of being guessed automatically.
- The API has no unique write key. One recent protocol with the same patient and exact determination set is the accepted evidence; the API cannot distinguish that from a separate, intentionally identical order in the same window. A LabWin-supported idempotency key or stronger server-side correlation would be needed to remove that residual ambiguity.
- The mock verifies client behavior, not Biodata's acceptance of `TipoDoc` in a create request. Confirm that field against the real LabWin before enabling API writes for a laboratory; the assumption remains open.
