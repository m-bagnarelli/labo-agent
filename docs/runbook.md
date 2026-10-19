# Runbook — operating staging and local checks without leaking secrets

Recipes that cost a session time to learn. Setup, environments and the Meta ids live in `README.md`; this is how to *operate* them. Never paste a secret into a command line or a chat: it ends up in transcripts and shell history.

## Credentials: let Railway inject them

Railway project `labo-agent`, environment `staging`, service `api`. Run `railway link` once per machine, and pass `--service` and `--environment` anyway so a command never hits the wrong environment. Anything that needs a staging credential (S3 bucket, Meta Graph API, Anthropic key) runs under the service's own variables:

```bash
railway run --service api --environment staging -- <command>
```

- **Never print the environment wholesale** (`env`, `env | cut -d= -f1`, `printenv`): `GOOGLE_SERVICE_ACCOUNT_JSON` is multiline and its private key prints in full (a key had to be rotated on 2026-09-26). To see variable *names*: `railway run … -- python3 -c "import os; print(sorted(os.environ))"`. To check one value exists, test it inside the command instead of echoing it.
- `mcp__railway__list_variables` (and `railway variables`) dumps every secret — avoid it when one `railway run` answers the question.
- **Running the API locally under `railway run`:** blank `WA_ACCESS_TOKEN`, `ANTHROPIC_API_KEY` and `S3_*`, and override `DATABASE_URL`, `TENANTS_CONFIG_PATH` and `ADMIN_API_TOKEN`. Otherwise the in-process outbox worker acts on staging (sends WhatsApp, writes the bucket).
- The system python.org Python on macOS fails TLS (no CA bundle); use the project venv (`uv run python …`).

## Reading staging

**The latest conversation** — the admin API with the bearer, from a small script run with `railway run --service api --environment staging -- uv run python script.py`:

- base `https://$RAILWAY_PUBLIC_DOMAIN`, header `Authorization: Bearer $ADMIN_API_TOKEN`
- `/admin/conversations?limit=50` (pick the max `last_message_at`) → `/admin/conversations/{id}/messages` and `/admin/conversations/{id}` (request slots, order extraction, per-turn agent transcript)
- mask digit runs (DNI, phones) before printing

**Tables the bearer cannot reach** (`/admin/config/*` needs an operator session: `coverage_entries`, `practice_catalog`, `practice_aliases`) — read-only over SSH:

```bash
railway ssh --service api --environment staging -- sh -c 'cd /app && .venv/bin/python -c "…"'
```

Inside: asyncpg on `DATABASE_URL` with `+asyncpg` stripped, `SET default_transaction_read_only = on` first, print JSON, analyse locally. Staging's Postgres does have a public TCP proxy, but going through it means copying its credentials to the laptop; SSH keeps them on the service. The first `railway ssh` on a machine must run in a real terminal (it asks to accept the host key; a non-interactive shell fails with «Host key verification failed»).

**Loading the laboratory's study synonyms** (`scripts.seed_practice_aliases`, roadmap «Study synonyms»): the CSV (`escrito;abrevs`, abbreviations joined by `+`) must be in the deployed image, so commit it under `data/` and let it deploy first. Then, in a real terminal:

```bash
railway ssh --service api --environment staging -- sh -c 'cd /app && .venv/bin/python -m scripts.seed_practice_aliases --file data/practice_aliases_labdemo.csv --dry-run'
```

The dry run lists every problem (an abbreviation not in the catalog, two texts with the same key and different practices) and writes nothing; without `--dry-run` it upserts by key and never deletes. The bot sees the new studies within 10 minutes (table cache) or after a restart.

**Cancelling a deployment** — neither the CLI nor the MCP has it; the GraphQL mutation `deploymentCancel(id)` with the CLI's token works.

**Meta stops delivering webhooks** — see README «Gotchas that cost us time» (re-subscribe the WABA).

## Golden conversations

`python -m scripts.golden` drives turns itself against the **local** Postgres and costs credits (real model). Ask before running; prefer `--only <scenario>` for what a change touched.

- **Stop any local `uvicorn app.main:app` first.** Its in-process outbox worker claims the golden's turns on the same database and produces random failures (`StaleTurn('version 10 != 9')`, a few scenarios red). `mock_labwin` can stay up.
- The harness drains the queue ignoring due times, so deferred notices (the 8 s «estoy registrando») still show in its transcripts.
- Setup and flags: README «Golden conversations».

## Vision on sample orders (ad hoc)

`LLMProvider.extract_order` against a local file, with staging's key and nothing else live:

```bash
railway run --service api --environment staging -- env LANGFUSE_PUBLIC_KEY= LANGFUSE_SECRET_KEY= \
  DATABASE_URL=postgresql+asyncpg://x@localhost/x uv run python <script>
```

Costs credits — ask first. Never commit patient order images (`sample_order*.png` is gitignored).

## Operator panel screenshots without a backend

For before/after screenshots of `admin-ui/` changes at identical fixtures:

1. `cd admin-ui && npx vite --port 5173`
2. In Playwright, intercept the API — `page.context().route(/\/admin\/(?!-ui)/, …)` — and fulfil `/admin/portal` (login name), `/admin/session`, `/admin/sedes`, `/admin/conversations`, `/admin/conversations/{id}` and `…/messages` with fixtures; for configuration also `/admin/config/summary`, `/admin/config/coverage`, `/admin/config/practices`, `/admin/config/practice-aliases` and its nomenclator search `…/practice-aliases/nomen` (shapes in `admin-ui/src/lib/coverage.ts` and `practices.ts`); for «Mi perfil» `/admin/profile` (`admin-ui/src/lib/profile.ts`); for «Usuarios» `/admin/config/operators` (`admin-ui/src/lib/operators.ts`, needs `role: "admin"` in the session). A 403 on `/admin/session` shows the login; `must_change_password: true` in it shows «Elegí tu contraseña».

## Locked-out admin

The env-seeded demo admin (`ADMIN_UI_USERNAME`) gets back in through the seed: set a new `ADMIN_UI_PASSWORD` and run `python -m scripts.seed_tenants` (every deploy runs it). It rehashes the password, re-enables the row and clears any forced change (ADR 0085). Do not point `ADMIN_UI_USERNAME` at another laboratory's admin: the seed re-homes that row onto `labdemo`. An operator who forgot their password gets a new temporary one from an admin of their laboratory («Configuración → Usuarios»). Admins are not edited from the panel: another admin is reset with `app.admin.passwords.hash_password` on their row.
3. The Playwright sandbox has no global `URL`: parse paths with a regex. It writes only under the repo, in `.playwright-mcp/` (gitignored); delete it when done.

Mariano reviews UI work from these screenshots, one increment at a time. React edits still go through React Doctor (`.cursor/rules/admin-ui.mdc`).
