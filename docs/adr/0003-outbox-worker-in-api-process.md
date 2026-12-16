# ADR 0003 — Outbox worker runs inside the API process

**Date:** 2026-08-07 · **Status:** accepted

## Context

The outbox needs a consumer. Options: a separate Railway service (its own container), or an asyncio task inside the API process.

## Decision

Run `OutboxWorker.run_forever()` as an asyncio task started in the FastAPI lifespan, in the same process as the API.

The design does not depend on this: claiming uses `FOR UPDATE SKIP LOCKED`, so N consumers are already safe. Splitting the worker into its own Railway service later is a deployment change (start command `python -m app.workers.run`), not a code change.

## Consequences

- One Railway service per environment, one bill, one deploy.
- Worker throughput shares the API's event loop; fine at expected volumes (a few messages per minute), revisit if LLM calls or LabWin writes start blocking.
- A crashed/restarting API also pauses the queue — acceptable, since queued items stay `pending` and are picked up on restart.

**Amended by ADR 0109 (2026-12-16):** there are no LabWin writes any more; the worker's slow calls are the model and
Meta. An order's close only queues it for the sede's InterChg TXT.
