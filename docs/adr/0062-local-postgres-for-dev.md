# ADR 0062 — Local Postgres for development

**Date:** 2026-09-23 · **Status:** accepted  
**Supersedes:** ADR 0002 for laptops (staging and production on Railway are unchanged)

## Context

ADR 0002 pointed every laptop at the staging Postgres. The tools-engine
redesign (ADR 0061) rewrites the schema and breaks behaviour mid-way, and
the shared database made that costly: a local app and the staging worker
drain the same `outbox`, `/reset` and migrations from a laptop hit staging,
and the golden conversations need a database they can wipe freely.

## Decision

- `docker-compose.yml` runs Postgres 16 on `localhost:5432`
  (`postgres`/`postgres`, database `labo_agent`), which is already the
  default `DATABASE_URL` in `app/config.py`. Data lives in the named volume
  `labo_agent_pg`.
- `.env.example` points at it. Staging stays reachable through its TCP
  proxy for the few tasks that need real staging data (read-only replay).
- Production is still unreachable from laptops.

## Consequences

- Docker Desktop is part of the development loop (a tool, not a Python
  dependency).
- The two-consumers-on-one-queue surprise from ADR 0002 is gone locally.
- Migrations are exercised locally before they reach staging's pre-deploy.
