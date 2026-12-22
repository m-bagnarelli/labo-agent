# ADR 0111 — An operator reviews each order before the TXT

**Date:** 2026-12-21 · **Status:** accepted
**Builds on:** ADR 0109 (InterChg TXT)

## Context

An operator generates the file, but every mapped order in the queue went in it: a wrong one could not be taken out or
fixed without leaving the panel.

## Decision

1. **Opt-in per laboratory:** `labwin_txt.require_approval`, off by default. On, only approved orders go in a file.
2. **Three decisions:** approve, correct (name, DNI, insurer, practices to remove) or reject, with its reason.
   Rejection is final and never goes out, even if the laboratory later turns the review off.
3. **A decision is bound to the version the operator read.** A correction raises the version and withdraws the
   approval, so what was approved is exactly what goes out. A stale decision gets a 409.
4. **Corrections sit beside the original**, in their own column, applied when the file is built: what the patient sent
   is never rewritten.
5. **The export checks again.** Under the same row lock it re-reads the review and the LabWin codes; an order without a
   code cannot be approved and is still held if the code disappears later.

## Consequences

- The patient is not told of a rejection automatically: the operator writes to them from the conversation.
- Adding a practice is not a correction yet; the operator rejects the order or loads it by hand.
