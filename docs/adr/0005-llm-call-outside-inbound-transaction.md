# ADR 0005 — The LLM call runs outside the inbound transaction

**Date:** 2026-08-08 · **Status:** accepted

## Context

F0 processed an inbound message in a single transaction: advisory lock →
dedupe insert → enqueue fixed reply → commit. That worked because nothing
inside the transaction was slow. F1 replaces the fixed reply with an LLM call
that takes seconds — sometimes many. Holding the per-conversation advisory
lock and a pooled DB connection across that call would serialize unrelated
work, exhaust the pool under mild concurrency, and make Postgres availability
hostage to Anthropic latency.

There is also a failure-shape problem: if the LLM call ran inside the F0
transaction and failed persistently, the rollback would erase the inbound
message and its dedupe row. After Meta exhausted its webhook retries the
patient's message would simply not exist — violating F1's exit criterion that
no input leaves a patient without a reply.

## Decision

`InboundService.handle()` uses two transactions with the decision in between:

1. **Tx1** — tenant lookup, conversation upsert, advisory lock, dedupe
   insert, snapshot of state + recent history. Commits immediately: the
   inbound message is durable before any slow or fallible work starts.
2. **Decide (no transaction)** — routing, knowledge lookups and the LLM call.
   Any exception here becomes a derivation decision, never a crash.
3. **Tx2** — re-acquire the advisory lock, **re-read the conversation
   state**, then apply the validated FSM transition and enqueue the reply in
   the same transaction (the F0 invariant: outbox rows commit atomically with
   the state change that originates them).

The re-read in Tx2 closes the race the split opens: while the model was
thinking, an operator may have taken control (`CONTROLADO_POR_HUMANO`) or the
conversation may have been derived by a concurrent message. In that case the
drafted reply is discarded and the agent stays silent — the human owns the
conversation. Covered by `test_operator_takeover_during_llm_call_discards_reply`.

## Consequences

- Locks and connections are held for milliseconds, not model-latency.
- Every accepted message structurally produces a reply or a
  derivation-with-reply; LLM/knowledge failures degrade to `DERIVADO_HUMANO`.
- A crash *between* Tx1 and Tx2 leaves a persisted inbound with no reply and
  no retry (Meta's webhook retry is correctly deduped). Accepted for F1: the
  window is tiny, the failure needs a process death at exactly the wrong
  moment, and the message is visible in the panel for a human to pick up. If
  it ever matters, the fix is an "unanswered inbound" sweep, not a redesign.
- Two lock acquisitions per message instead of one: negligible against the
  LLM call it brackets.
