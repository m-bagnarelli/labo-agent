# ADR 0088 — Permission tests for the operator panel

**Date:** 2026-10-19 · **Status:** accepted
**Amends:** AGENTS.md «sin suite de tests» (2026-08-22)

## Context

The unit suite was deleted on 2026-08-22: it targeted a pipeline ADR 0061
replaced, and the bot's behaviour is graded by the golden conversations. ADR
0085 and 0087 added rules that no conversation exercises — who logs in, who
edits whom, who holds a conversation — checked only by hand, PR by PR. A
regression there exposes an account or leaves a patient unanswered, silently.
Mariano asked for tests of these rules, run locally and in CI.

## Decision

1. **Scope: the operator panel's permissions only.** `tests/` covers login and
   the session gate, «Mi perfil», the login throttle, «Usuarios» (roles,
   self-edit, other laboratories, two admins demoting each other) and
   per-operator control (take, take away, write, give back, finalize, pick
   practices, message authors, «Sin responder»). The bot is still graded by
   golden conversations; no LLM or WhatsApp is called.
2. **Real Postgres, real HTTP.** The FastAPI app runs in-process through
   httpx's ASGI transport, without its lifespan (no outbox worker), against
   `TEST_DATABASE_URL` — `labo_agent_test` on the docker compose Postgres by
   default. The database is created if missing, migrated with Alembic once per
   run and truncated before each test. A database that is not local or whose
   name lacks `test` is refused.
3. **Two dev dependencies** in a `test` group: `pytest`, `pytest-asyncio`
   (`uv run --group test pytest`). httpx is already a runtime dependency.
4. **CI runs them, blocking**, with a Postgres service, next to ruff. As CI is
   Railway's deploy gate, a failing permission test blocks a deploy.
5. **The working rule stands:** tests are not written or run on the agent's
   own initiative; which ones, and when, is agreed with Mariano (AGENTS.md).

## Consequences

- A change to `app/admin/` or the handoff rules runs against these tests in CI.
- Each test hashes a few scrypt passwords and talks to Postgres: the suite is
  seconds, not milliseconds; it stays small on purpose.
