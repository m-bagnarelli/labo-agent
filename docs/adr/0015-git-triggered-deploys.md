# ADR 0015 — Git-triggered deploys: branch per environment, config as code

**Date:** 2026-08-12 · **Status:** accepted · **Amended:** 2026-09-17

## Context

Every deploy so far was a `railway up` upload from whatever working tree the
developer happened to have open. Railway records no commit for those: the
service's whole deployment history showed `-` in the commit column, so *what is
running in staging* was unanswerable, a rollback meant reconstructing a tree by
hand, and a deploy could not be reproduced.

That was not theoretical. On 2026-08-12 the staging container was running
`origin/main` (F3 work) while the developer's `main` sat two commits ahead on a
change the operator panel had already been rebuilt against — the panel was broken
against staging and nothing surfaced it.

Meanwhile the build and deploy settings (builder, pre-deploy migration, start
command, healthcheck) lived only in the Railway dashboard: unversioned, with no
diff and no review.

## Decisions

**1. Deploys are triggered by git, one branch per environment.**
`main` → the `api` service in `staging`. A `production` branch → the
`api-production` service in `production`, moved deliberately rather than by
merging day-to-day work. Railway cannot promote a built image from one
environment to another, so the branch *is* the promotion mechanism, and it
doubles as an auditable pointer: `git rev-parse production` answers what is in
production and `git log production..main` lists what is not shipped yet.

`railway up` remains available as an escape hatch (see Rollback), but it is no
longer the normal path.

Caveat found while wiring staging: the trigger branch could **not** be set
through Railway's API — `connect_service_source` with an explicit branch fails
with `ServiceInstance not found` every time, while the same call without one
connects the repo and leaves the branch unset. Unset means Railway follows the
repo's default branch, which is `main`, so staging is correct by coincidence
rather than by configuration — and changing the GitHub default branch would
silently move what staging deploys. Production, which needs a *non-default*
branch, therefore has to be connected from the dashboard.

**2. Build and deploy configuration lives in `railway.json`.**
Builder, `preDeployCommand` (migrate then seed tenants), start command and
healthcheck are versioned with the code they deploy, so a commit fully
describes its own deployment. Config in code overrides the dashboard per
deployment without rewriting it.

Railway's schema allows only **one** pre-deploy command (`maxItems: 1`), so
the chain is a single `sh -c`: `alembic upgrade head` then
`PYTHONUNBUFFERED=1 python -m scripts.seed_tenants`. The seed is idempotent
and reads `TENANTS_CONFIG_PATH` (staging → `tenants.staging.json`; production
keeps the default `tenants.json`). Do not hardcode those paths here.

That override is load-bearing: a dashboard-only seed command never ran on
GitHub deploys, so a phone-number id change in `tenants.staging.json` stayed
out of Postgres until someone seeded from the Railway shell.

The restart policy is deliberately *not* declared: its current dashboard value
was not readable through the API, and declaring it in code would silently
override whatever is configured. Watch patterns are declared, so a
documentation-only push does not redeploy staging — with the known trade-off
that empty commits stop triggering deploys (use *Deploy latest commit*).

**3. `DATABASE_URL` is a Railway reference variable, not a copied string.**
It was a literal connection string with the password baked in, because Railway
publishes `postgresql://…` while the app needs `postgresql+asyncpg://`. Two
failure modes: a Railway password rotation breaks the service silently, and an
environment duplication carries staging's database straight into production.
`Settings` now rewrites a plain `postgres://` or `postgresql://` URL onto the
asyncpg driver, which covers both consumers of `settings.database_url` — the
engine and Alembic — and lets the variable be `${{Postgres.DATABASE_URL}}`.

**4. CI gates deploys, and CI is ruff only.**
A GitHub Actions workflow runs `ruff check` and `ruff format --check`; Railway's
*Wait for CI* holds the deployment until it passes. That toggle lives in the
dashboard and has no API equivalent, so it is set by hand — and a service
reconnected from scratch has to have it set again. The test suite is
deliberately excluded: it runs against the staging Postgres and recreates
`labo_agent_test` there (ADR 0002), so running it on every push would require
database credentials in GitHub secrets and would collide with a developer's
local run. Tests stay coordinated by hand (AGENTS.md).

Both ruff itself and its rule set are pinned. Left implicit, the rule set is
whatever the installed binary defaults to, and a ruff release would turn
untouched code into a blocked deploy. `migrations/versions` is excluded from
lint *and* format for the same reason: those files are autogenerated.

**5. PR environments stay off.** Each would need its own Postgres, and the app
reaches Meta, Anthropic, Google Sheets and the media bucket — an ephemeral
environment either duplicates all of that or is not a useful test.

## Consequences

- A deployment row now carries a commit SHA; staging is identifiable again.
- Pushing to `main` deploys to the environment Meta's webhook points at. The
  healthcheck keeps the previous container serving until the new one answers,
  and a failing pre-deploy aborts the deploy without touching what is running.
- **Rollback:** *Redeploy* the previous deployment from the dashboard, or
  `git revert` and push. Rolling the image back does **not** roll back a
  migration — `preDeployCommand` has already run `alembic upgrade head`, so the
  database stays ahead of the code. Keep migrations additive; a destructive one
  needs an accepted outage window and an explicit `alembic downgrade`. Tenant
  seed re-runs from the rolled-back image's config file (idempotent).
- During a zero-downtime deploy the old container briefly serves against the new
  schema — the same reason migrations stay additive.

## Production runbook (not executed yet — F3)

Production is a shell: 3 variables, F0-era code, and Meta's single test number
points its only callback URL at staging. Wiring it is part of F3 prep:

1. Load its ~20 variables with production values — a distinct
   `ADMIN_API_TOKEN`, `ENVIRONMENT=production`, `DRY_RUN=true` until flipped by
   hand. `ENVIRONMENT` is load-bearing beyond logging: the `/reset` command
   (ADR 0016) is gated on `!= "production"` and that gate is fail-open, since
   `Settings.environment` defaults to `"local"`. A missing or misspelled value
   leaves a conversation-wiping command reachable by any patient.
2. Create the environment's own media bucket and attach its `S3_*` reference
   variables.
3. Set `DATABASE_URL=${{Postgres.DATABASE_URL}}` — never a copy of staging's.
   **Order matters: not before step 6.** The service today holds a hand-edited
   `postgresql+asyncpg://` literal because it runs F0-era code, which predates
   the `Settings` normalizer (`e768f6d`). Railway's reference resolves to
   `postgresql://`, and code without the normalizer cannot build an async
   engine from that scheme — swapping the variable while the old build is live
   breaks the boot. Swap it in the same pass that deploys current code.
4. Seed tenants. The webhook drops every message with no matching tenant row,
   and the production database is reachable only over the private network.
   `scripts/seed_tenants.py` now runs on every deploy as the second half of
   `preDeployCommand` (same command in staging and production; production must
   **not** set `TENANTS_CONFIG_PATH`, so it keeps `tenants.json`). A one-off
   `railway run` is no longer required for the first production deploy.
5. Provision production's own Meta number/app and point its webhook at the
   production URL. This is a Meta process, not a deploy problem — start it early.
6. Only then: `git branch production <tested sha>` and connect it to
   `api-production` **from the dashboard** — the API cannot set a non-default
   trigger branch (see decision 1).
