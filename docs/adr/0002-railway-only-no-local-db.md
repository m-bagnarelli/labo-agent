# ADR 0002 — No local database: dev and tests run against Railway staging

**Date:** 2026-08-07 · **Status:** accepted

## Context

Mariano doesn't want Docker or a local Postgres in the development loop. The project already targeted Railway for hosting with staging/production environments.

## Decision

- Railway project `labo-agent` with environments `staging` and `production`, each with its own Postgres instance and an `api` service (FastAPI). Provisioned via the Railway MCP.
- Local development and the test suite connect to the **staging** Postgres through its public TCP proxy (`DATABASE_URL` in `.env`). Tests recreate a separate `labo_agent_test` database on that instance and apply the real Alembic migrations.
- The **production** Postgres has no public proxy: only the deployed app reaches it over Railway's private network. Prod migrations run exclusively via the service's pre-deploy command (`alembic upgrade head`).
- `requirements.txt` contains just `-e .` — it exists only to make Railpack install dependencies; `pyproject.toml` remains the single source of truth.

## Consequences

- No local infra to manage; one shared dev database (concurrent `pytest` runs from different machines would collide on `labo_agent_test` — acceptable for a single developer).
- Tests pay network latency to Railway (~50s suite vs ~1s local).
- Staging data is disposable; prod is unreachable from laptops by design.
