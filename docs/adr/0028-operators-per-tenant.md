# ADR 0028 — Operators per tenant, cookie scoped to one laboratory

**Date:** 2026-09-17 · **Status:** accepted · **Amends:** ADR 0027 (SPA
login), ADR 0007 (still no per-operator author on `messages.source`)

## Context

The agent has been multi-tenant since day one (`tenants` / `sedes`, WhatsApp
resolved by `wa_phone_number_id`). The operator SPA was not: one
`ADMIN_UI_USERNAME` / `ADMIN_UI_PASSWORD` pair of env vars logged into a
global `/admin/*` that listed every conversation. That is enough for a LAB
DEMO, not for N laboratories or N people per lab.

## Decision

**1. `operators` table.** Each row is a human login bound to one `tenant_id`.
Username is unique across the product (case-insensitive) so the SPA form
stays user + password with no lab field. A laboratory may have many operators.
Passwords are stdlib `hashlib.scrypt` hashes; they are never stored in
`tenants.json`.

**2. Cookie carries tenant.** `labo_admin_session` payload is
`{u, t, exp}` (username, tenant UUID). The MAC still uses `ADMIN_API_TOKEN`
and mixes a fingerprint of the stored hash so a password change drops sessions.
Existing cookies from ADR 0027 (no `t`, MAC over the env password) fail closed
— operators log in again after deploy.

**3. Queue, sedes, thread, media are tenant-scoped** for cookie callers. A
conversation UUID from another lab is 404, not 403. `messages.source` stays
`human`; who wrote it is still the ADR 0007 leftover.

**4. Bearer stays a superuser.** `Authorization: Bearer ADMIN_API_TOKEN`
still authenticates `/admin/*` and sees every tenant (scripts / break-glass).
The SPA never sends it.

**5. Env vars seed, they do not authenticate.** `ADMIN_UI_USERNAME` /
`ADMIN_UI_PASSWORD` upsert the demo operator onto `labdemo` (else the first
tenant) during `python -m scripts.seed_tenants`. Empty skips the seed; login
then requires a row already in `operators`. `ADMIN_API_TOKEN` remains required
to sign cookies and to accept the bearer.

## Consequences

- Staging: keep the existing demo user/password in env; the next pre-deploy
  seed writes the hashed row. The login form does not change.
- Adding a second operator (or the first operator of a new laboratory) is a
  row in `operators` bound to that `tenant_id`. Username must be unique
  across the product. There is no panel or API for this yet — insert the
  hashed password (stdlib `hashlib.scrypt` via `app.admin.passwords.hash_password`).
  A new laboratory itself is still a block in `tenants.json` / `tenants.staging.json`
  plus `seed_tenants`.
- Production still fails closed until `ADMIN_API_TOKEN` is set and at least
  one operator exists.
