# labo-agent

WhatsApp conversational agent for LabWin-based clinical laboratories (first tenant: Laboratorio Galizia). [CLAUDE.md](CLAUDE.md) is the project index; design details live in [docs/](docs/).

Phase F0 (foundations) is complete: a WhatsApp message arrives, is persisted exactly once even when Meta retries, and a fixed reply goes out through the outbox. Verified against live Meta traffic — see [docs/phases/F0.md](docs/phases/F0.md).

## Local setup

Requires Python 3.12+. **There is no local database**: development and tests use the Railway *staging* Postgres ([ADR 0002](docs/adr/0002-railway-only-no-local-db.md)).

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env
cp tenants.example.json tenants.json
```

Fill in `.env`:

- `DATABASE_URL` — the staging Postgres public URL (Railway dashboard → `labo-agent` → environment `staging` → Postgres → TCP proxy). Paste it as given: a plain `postgresql://` URL is rewritten onto the asyncpg driver by `Settings`. **Never point this at production.**
- `WA_*` — the Meta credentials (see below).

Then seed the tenant rows. This is required: the webhook resolves which laboratory a message belongs to by the WhatsApp phone number id, and without a matching tenant row every message is dropped.

```bash
python -m scripts.seed_tenants
```

Run the API (the outbox worker runs inside the same process, see [ADR 0003](docs/adr/0003-outbox-worker-in-api-process.md)):

```bash
uvicorn app.main:app --reload
```

Run the LabWin mock, when working on anything that talks to LabWin:

```bash
uvicorn mock_labwin.main:app --port 8078
```

Run the tests. DB tests recreate a `labo_agent_test` database on the staging instance and apply the real Alembic migrations, so each run also proves the migrations work. The app's own database is never touched.

```bash
pytest
```

To capture a full run for later analysis — useful because the suite talks to a remote
database and is slow enough that you do not want to run it twice:

```bash
pytest -q -rf --tb=short 2>&1 | tee /tmp/pytest.log   # summary + short tracebacks
tail -40 /tmp/pytest.log                              # the counts and the failure list
```

`-rf` lists every failure by name at the end, `--tb=short` keeps each traceback to the
assertion plus its frame. Add `-x` to stop at the first failure when a single bug is
cascading, or `pytest tests/test_order_flow.py -q` to run one file.

⚠️ **The suite has not been green since F2** — see the audit section in
[docs/roadmap.md](docs/roadmap.md). `tests/test_order_flow.py` asserts a state the code
could not produce until the ADR 0017 fix, and the F3 tests have never been executed at all.
CI runs [ruff](.github/workflows) only, so a red suite does not block a deploy. Expect
failures on the first run and treat them as data, not as a broken checkout.

Migrations normally need no manual run — every Railway deploy applies them as a pre-deploy step. To apply them by hand:

```bash
alembic upgrade head
```

### Resetting a test conversation

Send **`/reset`** from the tester's WhatsApp. The conversation goes back to a first-contact state: message log, orders, LabWin audit rows and queued effects are deleted, and the conversation row is reset to `INICIO` with an empty context. The agent confirms and the next message starts a fresh flow.

The command is enabled whenever `ENVIRONMENT != "production"` (ADR 0016) — no extra configuration. In production it does not exist: the text is treated as an ordinary message, so a patient who types it gets a normal reply rather than a hint that the command is there.

Two things to know:

- **If a photo was mid-extraction, run `/reset` again.** A slow outbox item already claimed by a worker runs outside its transaction and can land after the purge, re-driving the conversation.
- Order photos already uploaded stay in the bucket as unreachable objects — their keys are derived from the `wa_message_id` the reset deletes.

### Two workers, one queue

While a local app runs against the staging database, **two outbox consumers share one queue**: yours and the deployed staging one. `FOR UPDATE SKIP LOCKED` hands each item to whichever claims it first, which is safe but confusing when debugging — an item you enqueue locally may be delivered inside the Railway container, and its logs are the ones to read. Stop the local app when debugging outbox behaviour.

## Environments (Railway)

Project `labo-agent`; each environment has its own app service and Postgres instance.

| Environment | Service | API | Database access |
|---|---|---|---|
| `staging` | `api` | https://api-staging-abb9.up.railway.app | Public TCP proxy (used by local dev and tests) |
| `production` | `api-production` | https://api-production-production-192d.up.railway.app | Private network only |

Both run with `DRY_RUN=true` until the manual switch in F3. That switch does two things now, not one: it enables real LabWin writes **and** it turns the pre-write gates from report-only into blocking ([ADR 0018](docs/adr/0018-gates-report-only-and-first-attempt-writes.md)). They are tied to a single setting on purpose — gates must block exactly when a real write can happen, and two flags could be set to disagree. Build and deploy settings — builder, the `alembic upgrade head` pre-deploy, the uvicorn start command and the `/health` check — live in [railway.json](railway.json), not in the dashboard, so a commit fully describes its own deployment.

Secrets live in Railway variables, never in the repo. `.env` is gitignored; `.env.example` is the template. `DATABASE_URL` is a Railway *reference* variable (`${{Postgres-d8UD.DATABASE_URL}}`) rather than a copied connection string; `Settings` rewrites Railway's `postgresql://` onto the asyncpg driver.

### Deploying

**Push to `main` and staging deploys itself** ([ADR 0015](docs/adr/0015-git-triggered-deploys.md)). Pushes that touch only documentation or tests are skipped by the watch patterns in `railway.json` (which also means an empty commit no longer triggers anything — use *Deploy latest commit* in the dashboard).

The trigger branch is not set explicitly: Railway falls back to the repo's default branch, which is `main`. Changing the default branch on GitHub would silently move what staging deploys.

A GitHub Actions ruff check gates the deploy: with *Wait for CI* on (enabled by hand in the service's dashboard settings — Railway exposes no API for it), a deployment sits in `WAITING` while the workflow runs and turns `SKIPPED` if it fails.

Production deploys from a **`production` branch**, moved deliberately, never by merging day-to-day work. It is not connected yet: production is still a shell and gets wired as part of F3 (runbook in ADR 0015). Useful meanwhile:

```bash
git rev-parse production     # what is in production
git log production..main     # what is not shipped yet
```

**Rollback:** *Redeploy* the previous deployment from the dashboard, or `git revert` + push. Rolling the image back does **not** roll back a migration — the pre-deploy already ran `alembic upgrade head`, so the database stays ahead of the code. Keep migrations additive.

`railway up` still works as an escape hatch, but it uploads a working tree with no commit attached — exactly the traceability gap ADR 0015 closes. Prefer a push.

### Media bucket (order photos, F2)

Order photos are stored in a private S3-compatible Railway bucket ([ADR 0009](docs/adr/0009-media-storage-railway-bucket.md)) — one isolated bucket per environment. Staging's is `labo-agent-media`; the app service receives its credentials as `S3_*` reference variables, so there is nothing to copy by hand. Locally, leave the `S3_*` values empty to disable the media pipeline, or copy them from the staging service to run it against the real bucket.

## Operator panel (Retool)

The supervision panel is a Retool app consuming the `/admin/*` endpoints:

- **URL:** https://labagent--panel-conversaciones.retool.app (sign in with the Retool account)
- **Backend:** `app/admin/router.py` — conversation list (filter by state), full history (with `source`: agent vs operator), take/return control, write as human.
- **Auth:** `ADMIN_API_TOKEN` (static bearer token). Set in staging; **not yet set in production** — the panel is a staging tool until F1 reaches production.
- The panel polls the list every 5s and the open thread every 3s, and fires browser notifications when a conversation lands in `DERIVADO_HUMANO` (permission is requested on first use).

The token currently lives hardcoded in the Retool app's backend functions (the REST resource's default headers don't persist through the MCP); moving it to a Retool configuration variable is a pending cleanup.

## WhatsApp (Meta Cloud API)

Endpoints:

- `GET /webhook/whatsapp` — Meta's subscription handshake; echoes `hub.challenge` when `hub.verify_token` matches `WA_VERIFY_TOKEN`.
- `POST /webhook/whatsapp` — validates `X-Hub-Signature-256` against `WA_APP_SECRET`, answers 200 immediately, processes in the background. Inbound messages are deduped by `wa_message_id`, so Meta's retries are harmless. Outside `ENVIRONMENT=local`, a missing `WA_APP_SECRET` makes the endpoint reject everything: a public URL with no signing secret would accept forged payloads.

### Current Meta setup

App **LAC** (App ID `1688280395677086`), in development mode, using a Meta **test number** (`+1 555-630-0178`, phone number id `1040333952504598`, WABA `1646213480034328`). Its webhook points at the staging URL above and is subscribed to the `messages` field.

Four values go into the environment — `WA_VERIFY_TOKEN` (any random string you choose, which must match what you type in the Meta panel), `WA_APP_SECRET`, `WA_ACCESS_TOKEN` and `WA_PHONE_NUMBER_ID`.

To inspect or change the webhook without clicking through the dashboard:

```bash
curl -s -H "Authorization: Bearer <APP_ID>|<APP_SECRET>" "https://graph.facebook.com/v21.0/<APP_ID>/subscriptions"
```

### Gotchas that cost us time

**Test numbers only message allowlisted recipients.** Add each destination under WhatsApp → API Setup and complete its verification code, or sends fail with `(#131030)`.

**Argentine numbers carry a `9` that must be stripped when sending.** An inbound message from +54 11 3079-9821 arrives as `5491130799821`, but sending to that exact string is rejected — Meta wants `541130799821`. Handled by `to_sendable_phone()` in `app/providers/whatsapp.py`; the misleading error it produces is `(#131030)`, which reads like an allowlist problem. See [ADR 0004](docs/adr/0004-argentine-phone-normalization.md).

**Tunnel URLs expire.** To point Meta at your laptop:

```bash
cloudflared tunnel --url http://localhost:8000
```

The free tunnel gets a **new URL every run**, and Meta keeps delivering to the old one — silently, with no error on our side. If webhooks stop arriving, check the registered `callback_url` first. A stale ngrok URL from a previous session is exactly what broke this project's first live test.

## Repository layout

See [docs/architecture.md](docs/architecture.md). In short: `app/domain` is pure models, `app/providers` owns all external I/O, `app/services` orchestrates, `app/repositories` handles Postgres, `mock_labwin/` is a standalone simulator of the Biodata API.
