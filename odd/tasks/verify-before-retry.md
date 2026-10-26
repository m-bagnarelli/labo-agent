# Verify LabWin orders before retry
External-audit CRITICAL #2, opened as its own feature after preingreso (ADR 0100).
Scope: retry verification for non-idempotent `POST /Pacientes`; no unrelated LabWin retry redesign.

## Specs

- **S1 (audit finding).** Roadmap finding, verbatim: «verify-before-retry broken: the POST lacks `TipoDoc` (`intake.py:68-77`) but verify queries `TipoDoc "0"`; no `State` check (`labwin.py:177`); the mock pins `Fecha 08-08-2026` so reuse is never exercised; the opposite branch reuses an unrelated protocol (ADR 0018).»
- **S2 (safe retry rule).** Mariano chose: «Reutilizar si coinciden paciente y determinaciones; si no se puede verificar con certeza, frenar el POST y derivar a recepción.» On a retry, reuse only one protocol whose patient identity and complete set of order determinations match the pending write. If the result is absent, ambiguous, malformed, or cannot establish that match, do not issue another `POST /Pacientes`; fail the write so the existing handoff path takes over.
- **S3 (verification evidence).** Keep the write and lookup identity aligned (`TipoDoc` + `HClin`); require a successful LabWin read envelope before treating rows as evidence. The mock must create protocols in the current date window so the retry/reuse behavior is exercised rather than silently missed.
- **S4 (project docs).** Record the revised retry guarantee in an ADR and in the architecture, roadmap, changelog, and ADR index. Keep `docs/labwin-api.md` accurate about the `TipoDoc` write field, and leave the undocumented idempotency/error contract open in `docs/assumptions.md` with the mitigation and real-LabWin validation gap stated.

## Tasks

- **T1** · S1-S4 · inline · Tests first, then align the POST identity, validate and exactly compare retry candidates, update mock dates, and document the rule; run focused/full checks and the applicable differential check. _(commit: `278de2f`; one 427-line slice; `ask-on-risk` before any PR)_
- **T2 (dropped)** · S4 · inline · Separate documentation slice dropped; docs ship with the behavior in T1 to keep tests and docs alongside the same work unit. _(no commit)_

## Log

- **L1 (original request, verbatim):** «arranquemos el crítico #2»
- **L2 (decision, verbatim):** «Comparar orden y derivar si no prueba»; selected behavior: «Reutilizar si coinciden paciente y determinaciones; si no se puede verificar con certeza, frenar el POST y derivar a recepción.»
- **L3 (RED evidence):** `uv run pytest tests/test_labwin_retry.py -q` → 7 failed, 1 passed. The failures reproduce missing POST `TipoDoc`, unrelated/ambiguous/no-result/error-state retries continuing or reusing, and the mock's stale protocol date; the exact candidate test passes under the current broad reuse behavior.
- **L4 (plan adjustment):** Keep code, tests, and docs for this single behavior in one commit; T2's separate docs slice is dropped and folded into T1.
- **L5 (GREEN evidence):** Focused retry tests plus the existing non-numeric `Numero` regression test pass (12 passed); focused Ruff lint and format checks pass.
- **L6 (documentation scope):** The API contract example omits `TipoDoc` and assumption #2 keeps POST behavior undocumented, so S4 also updates `labwin-api.md` and `assumptions.md` without claiming real-LabWin verification.
- **L7 (documentation evidence):** Added ADR 0102 and updated the ADR index, architecture, roadmap, changelog, LabWin API contract note, and assumption #2. The roadmap marks CRITICAL #2 fixed while real endpoint acceptance/idempotency stay pending.
- **L8 (verification evidence):** Focused tests: 12 passed. Full suite: 139 passed, one Pillow `DecompressionBombWarning` on the existing oversized-image test. `ruff check .`, `ruff format --check .`, and `git diff --check` pass. Baseline/current first-attempt behavior outputs match exactly: exit 0, `{"calls": ["POST"], "numero": "733"}`, empty stderr. A pytest-runner comparison first varied only its elapsed-time text; the deterministic direct comparison passed.
- **L9 (commit evidence):** Work-unit commit `278de2f` (`fix(labwin): verify exact order before retry`), 427 authored changed lines. It is the only behavior slice; any PR/chain decision remains with Mariano (`ask-on-risk`).
- **L10 (native gate):** `gentle-ai review mode status` reports RDD globally on. The exposed `gentle_review` schema sends inspect-only `intendedUntracked` to assess, which the controller rejects. No review authority was bypassed; native assessment is unavailable until the facade contract is corrected or the candidate is explicitly left unreviewed.
- **L11 (work-unit boundary):** Rollback is `git revert 278de2f`: only the LabWin retry decision, matching logic, mock date, tests, and related docs; no schema/environment changes. Real LabWin runtime verification is unavailable (current first production tenant has no API); the mock's public POST→GET date-window path is exercised by the focused test. Any PR/chain plan remains Mariano's decision because this high-risk slice is 427 lines.
- **L12 (rebase onto main, 2026-10-25):** main gained #209 (Anthropic account/photo) and #210 (gates abbreviation). Rebased `feat/verify-before-retry`; only `docs/changelog.md` conflicted (both entries kept, ADR 0102 first). Post-rebase commits: `c4b89b3` (behavior/docs/tests), `a17bdaa` (ledger). Full suite on rebased branch: **154 passed** (was 139 — main's new tests included), one existing Pillow warning; `ruff check .`, `ruff format --check .`, `git diff --check` clean. The pre-rebase commit ids (`278de2f`, `b32b522`) and native target `sha256:1efcc665…` are superseded by the rebase; a fresh inspect is needed for the new candidate.
- **L13 (delivery):** Delivered as PR #211. Mariano authorized push + PR + merge (2026-10-25) with the native review explicitly declined for this candidate: it was never started (facade defect on the assess/inspect input; START not run in-session), he was informed, and chose to merge.

## Status

Implementation and verification are complete. Delivery: PR #211 (`feat/verify-before-retry`, squash-merge convention like #205–#210). The native review never ran — the facade rejected the assess/inspect input and the session extension forbids running START — and Mariano, informed, chose to merge without it; the candidate is therefore explicitly left unreviewed. Open: LabWin idempotency key and real acceptance of POST `TipoDoc` (assumptions #2).