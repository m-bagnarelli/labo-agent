# ADR 0002 — No local database: dev and tests run against Railway staging

**Date:** 2026-08-07 · **Status:** superseded for laptops by ADR 0062 (staging/production unchanged)

## Context

Mariano doesn't want Docker or a local Postgres in the development loop. The project already targeted Railway for hosting with staging/production environments.

## Decision

- Railway project `labo-agent` with environments `staging` and `production`, each with its own Postgres instance and an `api` service (FastAPI). Provisioned via the Railway MCP.
- Local development and the test suite connect to the **staging** Postgres through its public TCP proxy (`DATABASE_URL` in `.env`). Tests recreate a separate `labo_agent_test` database on that instance and apply the real Alembic migrations.
- The **production** Postgres has no public proxy: only the deployed app reaches it over Railway's private network. Prod migrations (and tenant seed) run exclusively via the service's pre-deploy command in `railway.json`.
- `requirements.txt` contains just `-e .` — it exists only to make Railpack install dependencies; `pyproject.toml` remains the single source of truth.

## Consequences

- No local infra to manage; one shared dev database (concurrent `pytest` runs from different machines would collide on `labo_agent_test` — acceptable for a single developer).
- Tests pay network latency to Railway (~50s suite vs ~1s local).
- Staging data is disposable; prod is unreachable from laptops by design.
- **Two outbox consumers share one queue.** A locally running app and the deployed staging app both poll the same `outbox` table, and `FOR UPDATE SKIP LOCKED` hands each row to whichever claims it first. This is safe by design — that is the point of the locking — but it surprises during debugging: an item enqueued locally may be delivered (or fail) inside the Railway container, so its logs are the ones to read. Cost us an hour on 2026-08-08 chasing a "missing token" that belonged to the staging worker. Stop the local app when debugging outbox behaviour, or watch both log streams.
