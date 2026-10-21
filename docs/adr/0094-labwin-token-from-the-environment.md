# ADR 0094 — The LabWin token comes from the environment

**Date:** 2026-10-21 · **Status:** accepted
**Amends:** ADR 0089 §4 (the last bullet: `labwin_bearer_token` leaves `tenants.json`) · **Does not change:** how a
sede reaches LabWin (`labwin_base_url`), the mock (no token), the WhatsApp token

## Context

A sede's LabWin bearer token could only be written in `tenants*.json`, which is committed, and `seed_tenants` copied
it in clear into `sedes.labwin_bearer_token`. Every token is empty today (staging talks to the mock, production has no
LabWin host yet), so nothing leaked; but the first laboratory with the API module would have had no other place to
put it. AGENTS.md: no secrets in code, everything through the environment.

## Decision

1. **The tenants file names a variable, never the token.** A sede takes `labwin_bearer_token_env`, e.g.
   `"LABWIN_TOKEN_DRALORENZATTI_QO"`; empty means no token (the mock, which checks none while its
   `MOCK_LABWIN_BEARER_TOKEN` is unset, as in staging). The value is set as a Railway variable on the
   service. The name must match `LABWIN_TOKEN_[A-Z0-9_]+`: the file also sets `labwin_base_url`, so a free name
   (`ANTHROPIC_API_KEY`, `WA_ACCESS_TOKEN`) would send another secret as a bearer to whatever host the file names.
2. **A literal token in the file is an error at load.** The old `labwin_bearer_token` field is still accepted when
   null or empty, so older files load; a value stops `load_tenants` (and so the pre-deploy seed and the app's
   startup) with a message naming the new field. Silently ignoring it would leave a committed secret in the
   repository and the sede without auth; failing makes whoever wrote it move it.
3. **Read from the process environment at call time** (`Sede.labwin_token()`, `os.environ`). Both readers — the
   LabWin write (`DeskEngine`) and the gate tables (`LabwinTables`) — go through it. Railway variables are real
   environment variables; a laptop's `.env` is read into `Settings` only, so a local token must be exported in the
   shell. At startup, a sede whose variable is unset logs `startup.labwin_token_missing` with the variable's name
   (never a value).
4. **Not stored.** `seed_tenants` writes NULL to `sedes.labwin_bearer_token`, which also scrubs a value an older seed
   left. The column stays (no migration for this); dropping it is a later cleanup.

## Consequences

- Rotating a token is a Railway variable change and a restart, no commit.
- A tenants file with a token in it fails the deploy's pre-deploy step instead of shipping.
- A missing variable is a warning, not a stop: the sede talks to LabWin without auth and LabWin's refusal hands the
  order to an operator, as any LabWin error does.
- `.cursor/install.sh`'s local mirror drops the variable name: the local mock runs without `MOCK_LABWIN_BEARER_TOKEN`.
