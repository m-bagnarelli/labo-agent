# labo-agent

WhatsApp conversational agent for LabWin-based clinical laboratories (first production laboratory: `dralorenzatti`; `labdemo`, «LAB DEMO», is the demo laboratory in staging and on laptops). [AGENTS.md](AGENTS.md) is the project index; design details live in [docs/](docs/).

Today the agent reads orders (photo or PDF), checks coverage and practices, collects the missing data and registers the order in LabWin after the patient confirms, with an operator panel to take over; staging writes against `mock_labwin`. Current state: [AGENTS.md](AGENTS.md) «Estado actual»; history: [docs/changelog.md](docs/changelog.md); operating recipes: [docs/runbook.md](docs/runbook.md).

## Local setup

Requires [uv](https://docs.astral.sh/uv/) and Docker; uv installs the Python pinned in `.python-version` (3.13). Development runs against a local Postgres started with `docker compose up -d` ([ADR 0062](docs/adr/0062-local-postgres-for-dev.md)); staging and production stay on Railway.

```bash
uv sync                     # creates .venv from uv.lock (runtime + dev group)
source .venv/bin/activate
cp .env.example .env
cp tenants.example.json tenants.local.json   # never overwrite tenants.json: it is tracked and production reads it
```

Fill in `.env`:

- `TENANTS_CONFIG_PATH=tenants.local.json` — the laboratories this laptop serves (the value in `.env.example`; `tenants.local.json` is gitignored). Unset, the app reads `tenants.json`, which is production's.
- `DATABASE_URL` — the local Postgres from `docker-compose.yml` (the value in `.env.example`). A plain `postgresql://` URL is rewritten onto the asyncpg driver by `Settings`. **Never point this at production.**
- `WA_*` — the Meta credentials (see below).
- `ADMIN_API_TOKEN` — shared bearer still accepted on `/admin/*` (scripts; sees every tenant). Also the HMAC key for the SPA session cookie.
- `SLACK_BOT_TOKEN` / `SLACK_REPORTS_CHANNEL` / `SLACK_ALERTS_CHANNEL` / `ADMIN_UI_PUBLIC_URL` — operator reports (ADR 0086) and failure alerts for the developers (ADR 0095) to Slack; setup in `docs/runbook.md`. Leave the token empty locally unless you are testing reports: empty means reports are saved but not posted.
- `LABWIN_TOKEN_<...>` — a sede's LabWin bearer token, only for a sede whose `labwin_base_url` is a real LabWin: the tenants file names the variable in `labwin_bearer_token_env` and never holds the token (ADR 0094; a literal `labwin_bearer_token` stops the load). The mock needs none while its `MOCK_LABWIN_BEARER_TOKEN` is unset (staging, local); if it ever enforces one, the sede names a `LABWIN_TOKEN_MOCK` variable like any other. It is read from the process environment, not from `.env`: export it in the shell to use one locally. In Railway, a service variable.
- `ADMIN_UI_USERNAME` / `ADMIN_UI_PASSWORD` — seed the demo operator for LAB DEMO (`labdemo`) during `python -m scripts.seed_tenants`. Empty skips that seed. Login is the `operators` table, not these vars. Never commit real values.

Then seed the tenant rows. This is required: the webhook resolves which laboratory a message belongs to by the WhatsApp phone number id, and without a matching tenant row every message is dropped. If `ADMIN_UI_*` are set, the same command also upserts the LAB DEMO operator (hashed) into `operators`.

```bash
python -m scripts.seed_tenants
```

Coverage (obras sociales) lives in Postgres per tenant (ADR 0067). Import it once — from the panel (⚙ «Configuración» → «Obras sociales» → «Importar»), from the client's sheet (`COVERAGE_SHEET_ID` + Google service account; staging has none since 2026-10-22, when its key was deleted after Railway's credentials incident — import a file there) or, on a laptop, from the golden fixture. Until a tenant is imported the bot has no coverage: coverage questions derive to a person.

```bash
python -m scripts.import_coverage labdemo --dry-run    # show the diff
python -m scripts.import_coverage labdemo
python -m scripts.import_coverage labdemo --json scripts/golden/fixtures/knowledge_coverage.json
```

The practice catalog (LabWin's nomenclator export with days and turnaround, ADR 0071) is optional locally: empty, the bot matches against the mock's `data.json`; imported, it matches against the laboratory's real list. Panel ⚙ «Configuración» → «Prácticas» → «Importar», or:

```bash
python -m scripts.seed_practices    # labdemo ← data/nomenclador_labdemo.csv
```

The laboratory's study synonyms, once validated, load as remembered studies on top of the catalog (`--dry-run` checks and counts only; recipe for staging in [docs/runbook.md](docs/runbook.md)):

```bash
python -m scripts.seed_practice_aliases --file data/practice_aliases_labdemo.csv
```

A laboratory's particular price list replaces the one it had ([ADR 0096](docs/adr/0096-particular-prices-from-the-laboratory-list.md)):

```bash
python -m scripts.seed_practice_prices --tenant dralorenzatti --valid-from 2026-03-07
```

A laboratory's first preparation texts ([ADR 0108](docs/adr/0108-study-preparation-from-the-laboratorys-texts.md)); afterwards the panel keeps them:

```bash
python -m scripts.seed_study_preparations --tenant dralorenzatti
```

Run the API (the outbox worker runs inside the same process, see [ADR 0003](docs/adr/0003-outbox-worker-in-api-process.md)):

```bash
uvicorn app.main:app --reload
```

Run the LabWin mock, when working on anything that talks to LabWin:

```bash
uvicorn mock_labwin.main:app --port 8078
```

The only tests are the operator panel's permission tests (`tests/`, ADR 0088): login and
sessions, «Mi perfil», «Usuarios», taking a conversation, «Sinónimos» written to every laboratory,
one laboratory never reaching another's rows, and the WhatsApp webhook's signature check and
dedupe. They run against a local
Postgres database `labo_agent_test` (created and migrated on the first run; override with
`TEST_DATABASE_URL`, which must be local and contain `test`), and in CI:

```bash
docker compose up -d
uv run --group test pytest -q
```

The bot's behaviour is verified with the golden conversations below (the old unit suite was
deleted on 2026-08-22).

Migrations and tenant sync normally need no manual run — every Railway deploy runs `alembic upgrade head` and then `python -m scripts.seed_tenants` as a pre-deploy step (the seed reads `TENANTS_CONFIG_PATH`; staging points it at `tenants.staging.json`, production keeps the default `tenants.json`). To apply migrations by hand:

```bash
alembic upgrade head
```

### Resetting a test conversation

Send **`/reset`** from the tester's WhatsApp. The conversation goes back to a first-contact state: message log, orders, LabWin audit rows and queued effects are deleted, and the conversation row is reset to `INICIO` with an empty context. There is no chat bubble — when the wipe is committed the agent reacts 👍 on `/reset` (ADR 0046). The next message is a true first touch.

The command is enabled whenever `ENVIRONMENT != "production"` (ADR 0016) — no extra configuration. In production it does not exist: the text is treated as an ordinary message, so a patient who types it gets a normal reply rather than a hint that the command is there.

Order photos already uploaded stay in the bucket as unreachable objects — their keys are derived from the `wa_message_id` the reset deletes.

## Golden conversations

Scripted patients against the real model, graded on outcomes (request
status, LabWin write and its `HClin`/sede, handoff, forbidden words), never
on wording (ADR 0061 §8). Scenarios live in `scripts/golden/scenarios.py`; they
run on labdemo unless `Scenario.tenant` names another laboratory (the
`one_sede_*` ones run on dralorenzatti, whose catalog comes from the local
database: seed it first). Synonyms and «no se hace» marks come from the local
database too, as in the app: seed them first (`scripts.seed_practice_aliases`).

```bash
docker compose up -d
uvicorn mock_labwin.main:app --port 8078 &
TENANTS_CONFIG_PATH=tenants.staging.json python -m scripts.seed_tenants   # labdemo's number (ADR 0089)
ANTHROPIC_API_KEY=... TENANTS_CONFIG_PATH=tenants.staging.json python -m scripts.golden
python -m scripts.golden --only photo_happy_path --show   # one scenario, every reply
```

It refuses any `DATABASE_URL` that is not localhost (it resets the golden
conversations). A full run makes a few model calls per scenario and prints the tokens used; it costs credits: agree on it first, or run only the touched scenarios with `--only`. Stop any local `uvicorn app.main:app` first — its outbox worker races the golden's turns ([docs/runbook.md](docs/runbook.md)).
Run it at the close of any change to the prompt, the tools or the engine.

## Environments (Railway)

Project `labo-agent`; each environment has its own app service and Postgres instance.

| Environment | Service | API | Database access |
|---|---|---|---|
| `staging` | `api` | https://api-staging-abb9.up.railway.app (Meta's webhook, Slack links); panel per laboratory: https://dralorenzatti-staging.up.railway.app/admin-ui/, https://labdemo-staging.up.railway.app/admin-ui/ | Private network only since 2026-10-22 (the public TCP proxy was removed after Railway's credentials incident; laptops use local Postgres, ADR 0062; reads go through `railway ssh`, see [docs/runbook.md](docs/runbook.md)) |
| `production` | `api-production` | https://api-production-production-192d.up.railway.app | Private network only |

**Staging writes for real against `mock_labwin`** since 2026-08-22 (see below), and production writes when its laboratories have the API. Whether an order is written is per laboratory (`has_labwin_api`, [ADR 0100](docs/adr/0100-preingreso-without-labwin-api.md)) plus the emergency brake `WRITES_PAUSED` ([ADR 0101](docs/adr/0101-writes-paused-instead-of-dry-run.md)); the pre-write gates always block. Build and deploy settings — builder, the migrate-then-seed pre-deploy, the uvicorn start command and the `/health` check — live in [railway.json](railway.json), not in the dashboard, so a commit fully describes its own deployment. Config in that file overrides the dashboard per deploy without rewriting it (a dashboard-only seed command therefore never ran on GitHub deploys).

Secrets live in Railway variables, never in the repo. `.env` is gitignored; `.env.example` is the template. `DATABASE_URL` is a Railway *reference* variable (`${{Postgres-d8UD.DATABASE_URL}}`) rather than a copied connection string; `Settings` rewrites Railway's `postgresql://` onto the asyncpg driver.

### Staging's LabWin is the mock

Since 2026-08-22 staging does not talk to the laboratory's LabWin at all ([ADR 0021](docs/adr/0021-mock-labwin-as-staging-labwin.md)). A second Railway service, `mock-labwin`, runs `mock_labwin/` from this same repo with its own config file ([railway.mock.json](railway.mock.json)) — different start command, no Alembic pre-deploy, since it has no database.

It is reachable **only on the private network**, at `mock-labwin.railway.internal:8080`. No public domain on purpose: the mock has no authentication, so a public URL would be an open write endpoint.

Two variables on the `api` service wire it up:

| variable | staging value | why |
|---|---|---|
| `TENANTS_CONFIG_PATH` | `tenants.staging.json` | every laboratory with the slug and sede slugs it has (or will have) in production, plus `labdemo` (staging only); `labwin_base_url` points at the mock and the numbers are ours (ADR 0089). Each laboratory also declares `has_labwin_api` (default `true`; `false` is the preingreso mode, ADR 0100). Never change a slug: `conversations.sede_id` and `labwin_writes.sede_id` reference them. |
| `WRITES_PAUSED` / `WRITES_PAUSED_TENANTS` | `false` / empty | the emergency brake (ADR 0101). `WRITES_PAUSED=true` pauses every laboratory; `WRITES_PAUSED_TENANTS=dralorenzatti,labdemo` pauses only those. A paused laboratory writes nothing: the order is prepared, the patient is told a person will take over, and the case lands in «Necesitan persona». It never relaxes the gates and never changes what is validated. There is no `DRY_RUN` any more — a laboratory without LabWin's API is `has_labwin_api: false` (ADR 0100). |

A deploy already syncs tenant rows from that file. To sync by hand (local `.env`, or a one-off against staging without waiting for a deploy):

```bash
TENANTS_CONFIG_PATH=tenants.staging.json python -m scripts.seed_tenants
```

Production keeps `tenants.json` and must not inherit `TENANTS_CONFIG_PATH`; its brake variables stay at their defaults unless an incident needs them.

The happy-path mapping (sheet `Código Mutual` → mock `ObraSoc`, dossier
`labwin_backend=mock`, protocols from 990001) is in [ADR 0023](docs/adr/0023-demo-happy-path-against-mock.md).
Verified live on staging: the api reaches `mock-labwin` over the private network
and a WhatsApp order ends with a `labwin_numero` and `labwin_writes.status=success`.
Production writes because its laboratories have `has_labwin_api: true`; to stop the writes, use the brake — not a code change.

### Deploying

**Push to `main` and staging deploys itself** ([ADR 0015](docs/adr/0015-git-triggered-deploys.md)). Pushes that touch only documentation or tests are skipped by the watch patterns in `railway.json` (which also means an empty commit no longer triggers anything — use *Deploy latest commit* in the dashboard).

The trigger branch is not set explicitly: Railway falls back to the repo's default branch, which is `main`. Changing the default branch on GitHub would silently move what staging deploys.

GitHub Actions gates the deploy (`.github/workflows/ci.yml`: ruff; the permission tests after `alembic upgrade head` + `alembic check`; the operator SPA's `tsc --noEmit`): with *Wait for CI* on (enabled by hand in the service's dashboard settings — Railway exposes no API for it), a deployment sits in `WAITING` while the workflow runs and turns `SKIPPED` if it fails.

Production deploys from a **`production` branch**, moved deliberately, never by merging day-to-day work. It is not connected yet: production is still a shell and gets wired as part of F3 (runbook in ADR 0015). Useful meanwhile:

```bash
git rev-parse production     # what is in production
git log production..main     # what is not shipped yet
```

**Rollback:** *Redeploy* the previous deployment from the dashboard, or `git revert` + push. Rolling the image back does **not** roll back a migration — the pre-deploy already ran `alembic upgrade head`, so the database stays ahead of the code. Keep migrations additive. Tenant seed is idempotent and re-runs from the image's `TENANTS_CONFIG_PATH` file, so a rollback also restores that commit's phone-number / sede rows.

`railway up` still works as an escape hatch, but it uploads a working tree with no commit attached — exactly the traceability gap ADR 0015 closes. Prefer a push.

### Media bucket (order photos, F2)

Order photos are stored in a private S3-compatible Railway bucket ([ADR 0009](docs/adr/0009-media-storage-railway-bucket.md)) — one isolated bucket per environment. Staging's is `labo-agent-media`; the app service receives its credentials as `S3_*` reference variables, so there is nothing to copy by hand. Locally, leave the `S3_*` values empty to disable the media pipeline, or copy them from the staging service to run it against the real bucket.

## Operator panel

Supervision is `/admin/*` plus the in-house SPA at `/admin-ui/` ([ADR 0027](docs/adr/0027-own-operator-panel.md), [ADR 0028](docs/adr/0028-operators-per-tenant.md)).

**Auth:** `POST /admin/login` with an `operators` row (username unique globally, bound to one tenant) sets an httpOnly session cookie scoped to that laboratory. `ADMIN_UI_USERNAME` / `ADMIN_UI_PASSWORD` only seed the LAB DEMO operator. The SPA never holds `ADMIN_API_TOKEN`. Bearer `ADMIN_API_TOKEN` is still accepted on `/admin/*` for scripts and sees every tenant. Every operator has «Mi perfil» (`/admin/profile`: display name, password); an account with a temporary password only reaches the session and the profile until it picks its own, and a deactivated one cannot log in. A laboratory's admins create accounts (operator or admin) in «Configuración → Usuarios» (`/admin/config/operators`) with a temporary password generated and shown once, and grant or take away admin (ADR 0085). Repeated failed logins are throttled for 15 minutes (429, ADR 0087): per username and IP, per IP, and per username across IPs. The cookie is `Secure` in every environment but `local`. Logout: `POST /admin/logout`. After this deploy, log in again — old cookies are invalid.

A new laboratory is a block in `tenants.json` / `tenants.staging.json` plus seed. `assistant_name` is how the bot introduces itself in the welcome (falls back to `name`). `portal_name` is the lab's name on the panel's login and header (falls back to `name` title-cased) and `portal_hosts` the hostnames that serve its panel; with a single lab the host need not be listed (ADR 0084). `portal_logo` (optional) is a path to the lab's logo under `admin-ui/public/`, e.g. `logos/dralorenzatti.png`, shown round beside the name. Its first operator is a row in `operators` (there is no admin UI for that yet). Two labs cannot share a username.

### Open the SPA locally

```bash
cd admin-ui
npm ci
npm run dev          # http://127.0.0.1:5173/admin-ui/  (proxies /admin/ to uvicorn)
```

With the API up (`uvicorn app.main:app --reload`) and a built SPA (`npm run build` in `admin-ui/`), the same UI is at http://127.0.0.1:8000/admin-ui/. Set the three `ADMIN_*` vars in `.env` first.

The queue polls every 5s, the open thread every 3s, and the browser notifies when a conversation lands in `DERIVADO_HUMANO` (permission on first use).

### Agent workflow (admin-ui only)

[Modern Web Guidance](https://developer.chrome.com/docs/modern-web-guidance) (Baseline 2024) before UI/CSS/client JS: `npx -y modern-web-guidance@latest search "<task>"` then `retrieve`. [React Doctor](https://www.react.doctor/docs/overview/quickstart) after React edits:

```bash
npm run doctor          # from admin-ui/; or from repo root:
npx --yes react-doctor@latest --verbose --scope changed -c admin-ui
```

Cursor loads `.cursor/rules/admin-ui.mdc` on `admin-ui/**` and the skills in `.agents/skills/modern-web-guidance/` + `.cursor/skills/react-doctor/`. CI runs React Doctor advisory (`blocking: none`) in the existing `CI` workflow.

## WhatsApp (Meta Cloud API)

Endpoints:

- `GET /webhook/whatsapp` — Meta's subscription handshake; echoes `hub.challenge` when `hub.verify_token` matches `WA_VERIFY_TOKEN` (constant-time compare).
- `POST /webhook/whatsapp` — validates `X-Hub-Signature-256` against `WA_APP_SECRET`, stores the message and schedules the conversation's turn in one transaction, then answers 200; the outbox worker runs the turn (ADR 0061). A database failure answers 500 so Meta retries. Inbound messages are deduped by `wa_message_id`, so Meta's retries are harmless. Outside `ENVIRONMENT=local`, a missing `WA_APP_SECRET` makes the endpoint reject everything: a public URL with no signing secret would accept forged payloads.

### Current Meta setup

App **LAC** (App ID `1688280395677086`), in development mode (Meta documents that some webhooks are not sent in Dev mode; it has worked so far), is staging's app. Webhooks point at the staging URL above and are subscribed to the `messages` field. Production gets its own app once Meta approves us as a Tech Provider ([ADR 0089](docs/adr/0089-whatsapp-numbers-per-laboratory.md)).

Each laboratory lists its numbers under `wa_numbers` in `tenants*.json`; a conversation belongs to the number the patient wrote to and every reply leaves from it. Staging only holds our own numbers, each with a role (ADR 0089):

| Number | `phone_number_id` | WABA | Role, tenant |
|---|---|---|---|
| Prepaid chip, `+54 9 11 6572-3152` (UI often `+54 11 15-6572-3152`) | `1385697831284957` | Lab Demo `1098489773032378` | Laboratory under test, lent to it: `dralorenzatti` |
| Meta test number, `+1 555-630-0178` | `1040333952504598` | Test WhatsApp Business Account `1646213480034328` | Development sandbox: `labdemo`. Messages only verified recipients |

Lending the chip to another laboratory is moving its entry in `tenants.staging.json` and pushing (`docs/runbook.md` «Add a laboratory to staging»). The old laboratory keeps its conversations; new ones start under the new one. Argentine `9` is stripped on send ([ADR 0004](docs/adr/0004-argentine-phone-normalization.md)).

Three values go into the environment — `WA_VERIFY_TOKEN` (any random string you choose, which must match what you type in the Meta panel), `WA_APP_SECRET` and `WA_ACCESS_TOKEN`. The token must reach every number's WABA: with a system-user token, assign each WABA to that system user. `WA_PHONE_NUMBER_ID` is gone: the numbers live in the tenants config.

To inspect or change the webhook without clicking through the dashboard:

```bash
curl -s -H "Authorization: Bearer <APP_ID>|<APP_SECRET>" "https://graph.facebook.com/v21.0/<APP_ID>/subscriptions"
```

### Gotchas that cost us time

**Meta can stop delivering webhooks silently.** On 2026-09-23 no inbound reached staging for hours while the app subscription, the WABA subscription and the number all looked healthy (two grey ticks on the phone, no POST in the logs). Re-subscribing the WABA fixed it after a few minutes. Run it with the service's own variables, never a pasted token:

```bash
railway run --service api --environment staging -- python -c "import os, httpx; print(httpx.post(f'https://graph.facebook.com/{os.environ[\"WA_API_VERSION\"]}/1098489773032378/subscribed_apps', params={'access_token': os.environ['WA_ACCESS_TOKEN']}).text)"
```


**Test numbers only message allowlisted recipients.** Add each destination under WhatsApp → API Setup and complete its verification code, or sends fail with `(#131030)`. Add an Argentine mobile **without the 9** (`+54 11 3079-9821`): we send to `541130799821`, and an entry typed with the 9 is stored as `+54 11 15-3079-9821` (`54111530799821`), which does not match (checked 2026-10-20). Meta lets you remove recipients only once every 24 hours.

**Argentine numbers carry a `9` that must be stripped when sending.** An inbound message from +54 11 3079-9821 arrives as `5491130799821`, but sending to that exact string is rejected — Meta wants `541130799821`. Handled by `to_sendable_phone()` in `app/providers/whatsapp.py`; the misleading error it produces is `(#131030)`, which reads like an allowlist problem. See [ADR 0004](docs/adr/0004-argentine-phone-normalization.md).

## Repository layout

See [docs/architecture.md](docs/architecture.md). In short: `app/domain` is pure models, `app/providers` owns all external I/O, `app/services` orchestrates, `app/repositories` handles Postgres, `mock_labwin/` is a standalone simulator of the Biodata API.
