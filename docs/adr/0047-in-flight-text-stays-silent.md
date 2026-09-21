# ADR 0047 — In-flight text stays silent; outcomes supersede Waiting

**Date:** 2026-09-21 · **Status:** accepted  
**Amends:** ADR 0005 (Tx2 discard of a drafted reply)

## Context

A photo ack already tells the patient the order is being read. A later text
while `EXTRACTING` (or `WRITING`) used to compose a `Waiting` bubble. That
send sits in the outbox until vision finishes: the worker does not poll while
a slow item runs. The extraction outcome then enqueues its own line (often a
derive). Both `wa_send_text` rows are claimed in the next batch, ordered by
id. When the outcome committed first, the patient saw the derive and *then*
“estamos procesando…”.

## Decision

1. **Hold in-flight text.** After Tx1, `handle()` returns without capture,
   compose, or Tx2. The dossier still records the turn as Haiku `skipped`.
   The next patient line is the photo ack already sent, or the extraction /
   write outcome.
2. **Empty acts are not an empty-compose derive.** `decide()` on in-flight
   text emits no acts; inbound must not treat that as a failed speak.
3. **Outcomes drop pending sends.** Before enqueueing a derive or a slow-item
   outcome, delete pending `wa_send_text` for that conversation so a Waiting
   row already queued cannot land after it.

## Consequences

- A FAQ typed during extraction is not answered until a later turn (the
  thread may already be `DERIVADO_HUMANO`).
- Tx2 still discards a drafted reply when the state is already human
  (ADR 0005); this ADR stops drafting that reply.
