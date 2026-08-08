# labo-agent

WhatsApp conversational agent for LabWin-based clinical laboratories (first tenant: Laboratorio Galizia). See [CLAUDE.md](CLAUDE.md) for the full project spec.

## Local setup (WIP — completed through F0 increment 1)

Requires Python 3.12+.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
cp .env.example .env          # fill in values
cp tenants.example.json tenants.json
```

There is no local database: development and tests use the **Railway staging** Postgres. Set `DATABASE_URL` in `.env` to the staging public URL (Railway dashboard → project `labo-agent` → environment `staging` → Postgres → TCP proxy; scheme must be `postgresql+asyncpg://`). Never point `.env` at the production database.

Apply migrations to staging (usually unnecessary — every Railway deploy runs `alembic upgrade head` as a pre-deploy step):

```bash
alembic upgrade head
```

Run the API:

```bash
uvicorn app.main:app --reload
```

Run tests (DB tests recreate a `labo_agent_test` database on the staging Postgres instance and apply the real migrations; the app's `railway` database is untouched):

```bash
pytest
```

## Environments (Railway)

Project `labo-agent`; each environment has its own app service and Postgres instance:

| Environment | Service | API | Database access |
|---|---|---|---|
| `staging` | `api` | https://api-staging-abb9.up.railway.app | Public TCP proxy (used by local dev/tests) |
| `production` | `api-production` | https://api-production-production-192d.up.railway.app | Private network only |

Both run with `DRY_RUN=true` until the F3 manual switch. Deploys run `alembic upgrade head` before starting (`pre-deploy command`), start with `uvicorn app.main:app`, health check on `/health`. The outbox worker runs inside the same process (ADR 0003).

## WhatsApp webhook

- `GET /webhook/whatsapp` — Meta's subscription handshake; echoes `hub.challenge` when `hub.verify_token` matches `WA_VERIFY_TOKEN`.
- `POST /webhook/whatsapp` — validates `X-Hub-Signature-256` against `WA_APP_SECRET`, answers 200 immediately and processes in the background. Inbound messages are deduped by `wa_message_id`, so Meta's retries are harmless. Outside `ENVIRONMENT=local` a missing `WA_APP_SECRET` makes the endpoint reject everything (a public URL with no signing secret would accept forged payloads).

Register the staging URL `https://api-staging-abb9.up.railway.app/webhook/whatsapp` in the Meta app. To point Meta at your laptop instead, expose it with a tunnel:

```bash
cloudflared tunnel --url http://localhost:8000
```

Seed the tenant/sede rows from `tenants.json` (idempotent; needed before the webhook can attribute messages to a laboratory):

```bash
python -m scripts.seed_tenants
```

Full local environment docs (Postgres, Meta test number, cloudflared, mock LabWin) land at the end of F0.
