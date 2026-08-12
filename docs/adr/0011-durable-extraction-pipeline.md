# ADR 0011 — Durable order-extraction pipeline behind the outbox

**Date:** 2026-08-10 · **Status:** accepted

## Context

F2 processed an order photo in two beats inside the API request: the ack went
out in Tx2, then the pipeline (Meta download → bucket → vision, seconds) ran
inline and its outcome applied in Tx3. A process death between the ack and Tx3
left the patient with an ack and no result — an acknowledged gap carried into
F3. A retry of the same photo was also non-idempotent at the `orders` level:
re-running the pipeline created a second order row.

F3 turns the pipeline into a durable effect and needs the exit-criterion
guarantee of zero duplicates under webhook and outbox retries.

## Decisions

**1. Extraction moves behind the durable outbox as a new item type
(`order_extract`).** The ack and the `order_extract` item are enqueued in the
*same* transaction (the F0 invariant: outbox rows commit atomically with the
state change that originates them). The outbox worker runs the pipeline
**outside** its claim transaction — ADR 0005 applies to the queue as much as
to the inbound path, and holding a pooled connection across vision latency
would serialize the worker. The outcome is then applied in a final transaction
that atomically: re-reads the conversation state under the advisory lock
(discarding the reply if an operator took over), persists the order row,
transitions the FSM, enqueues the patient-facing reply **and** marks the outbox
item done. A crash before that transaction leaves the item pending for a clean
retry; a crash after it means everything already committed. No half-applied
outcome exists.

**2. Orders are keyed by the originating `wa_message_id` (UNIQUE).** The order
row is created with `create_or_reuse` (`app/repositories/orders.py`): an insert
with `ON CONFLICT DO NOTHING`, so a retry after a crash reuses the existing row
instead of inserting a second one. `orders.wa_message_id` is nullable (only
photo-derived orders carry one) and Postgres unique constraints tolerate any
number of NULLs.

**3. `ExtractionService` becomes phase A only.** It returns the raw
`OrderExtraction` (download → bucket → vision) and persists nothing; the
service no longer takes a sessionmaker. Persistence and the patient-facing
decision live in the inbound outcome transaction.

## Consequences

- The F2 gap is closed: an ack can no longer be orphaned by a crash.
- Exact-once-after-retry with a single worker (the deployed shape). With
  multiple concurrent workers a slow item could in principle be claimed by two
  workers at once (the claim lock only lasts through the claim transaction);
  the order row is still never duplicated, and the residual risk is a duplicate
  patient-facing reply — accepted, matching the existing at-least-once contract
  for fast handlers.
- Behavior change vs F2: when an operator takes control while the pipeline
  runs, the outcome is discarded **and no order row is persisted** (F2 left an
  orphan extracted order in that case).
- The extraction context snapshot (sede, dni, attempts) travels in the outbox
  payload so routing sees the state the photo arrived in, unchanged from F2.
- Tests for the photo flow must now drain the outbox (`worker.run_once()`) to
  observe the outcome reply — the reply is no longer produced inside
  `InboundService.handle()`.
