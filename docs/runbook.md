# Runbook — operating staging and local checks without leaking secrets

Recipes that cost a session time to learn. Setup, environments and the Meta ids live in `docs/development.md`; this is how to *operate* them. Never paste a secret into a command line or a chat: it ends up in transcripts and shell history.

## Credentials: let Railway inject them

Railway project `labo-agent`, environment `staging`, service `api`. Run `railway link` once per machine, and pass `--service` and `--environment` anyway so a command never hits the wrong environment. Anything that needs a staging credential (S3 bucket, Meta Graph API, Anthropic key) runs under the service's own variables:

```bash
railway run --service api --environment staging -- <command>
```

- **Never print the environment wholesale** (`env`, `env | cut -d= -f1`, `printenv`): `GOOGLE_SERVICE_ACCOUNT_JSON` is multiline and its private key prints in full (a key had to be rotated on 2026-09-26). To see variable *names*: `railway run … -- python3 -c "import os; print(sorted(os.environ))"`. To check one value exists, test it inside the command instead of echoing it.
- `mcp__railway__list_variables` (and `railway variables`) dumps every secret — avoid it when one `railway run` answers the question. `railway variables --kv | cut -d= -f1` is not a names-only listing either: a multiline value (a JSON key) spills its other lines whole (2026-10-22). For names only, Railway's GraphQL `variables(projectId, environmentId, serviceId, unrendered: true)` printing the keys; to compare a secret with what a console shows, compare SHA-256 prefixes, never values.
- **`railway ssh -- <command>` joins its arguments and the remote shell splits them again**, so `-- sh -c '…'` runs only `sh -c` with the first word. Pass the whole command as one quoted string: `railway ssh --service api --environment staging -- 'cd /app && .venv/bin/python -m …'`. The recipes below do.
- **Running the API locally under `railway run`:** blank `WA_ACCESS_TOKEN`, `ANTHROPIC_API_KEY`, `SLACK_BOT_TOKEN` and `S3_*`, and override `DATABASE_URL`, `TENANTS_CONFIG_PATH` and `ADMIN_API_TOKEN`. Otherwise the in-process outbox worker acts on staging (sends WhatsApp, writes the bucket).
- The system python.org Python on macOS fails TLS (no CA bundle); use the project venv (`uv run python …`).

## Reading staging

**The latest conversation** — the admin API with the bearer, from a small script run with `railway run --service api --environment staging -- uv run python script.py`:

- base `https://$RAILWAY_PUBLIC_DOMAIN`, header `Authorization: Bearer $ADMIN_API_TOKEN`
- `/admin/conversations?limit=50` (pick the max `last_message_at`) → `/admin/conversations/{id}/messages` and `/admin/conversations/{id}` (request slots, order extraction, per-turn agent transcript)
- mask digit runs (DNI, phones) before printing
- an order whose extraction is exactly `illegible_fields: ["image"]`, answered in about a second, was never read: the pipeline refused the photo (`desk.photo_rejected` in the `api` logs says why), it is not a vision verdict

**Tables the bearer cannot reach** (`/admin/config/*` needs an operator session: `coverage_entries`, `practice_catalog`, `practice_aliases`) — read-only over SSH:

```bash
railway ssh --service api --environment staging -- 'cd /app && .venv/bin/python -c "…"'
```

Inside: asyncpg on `DATABASE_URL` with `+asyncpg` stripped, `SET default_transaction_read_only = on` first, print JSON, analyse locally. Staging's Postgres has no public TCP proxy since 2026-10-22 (removed after Railway's credentials incident; nothing used it): `railway ssh` is the way in, and it keeps the credentials on the service. The first `railway ssh` on a machine must run in a real terminal (it asks to accept the host key; a non-interactive shell fails with «Host key verification failed»).

**Loading the laboratory's study synonyms** (`scripts.seed_practice_aliases`, roadmap «Study synonyms»): the CSV (`escrito;abrevs`, abbreviations joined by `+`) must be in the deployed image, so commit it under `data/` and let it deploy first. Then, in a real terminal:

```bash
railway ssh --service api --environment staging -- 'cd /app && .venv/bin/python -m scripts.seed_practice_aliases --file data/practice_aliases_labdemo.csv --dry-run'
```

Synonyms are global (ADR 0079 amendment, 2026-10-21): without `--tenant` the script loads the file into every laboratory with a catalog and skips the ones without; `--tenant <slug>` loads one. The dry run lists every problem per laboratory (an abbreviation not in its catalog, two texts with the same key and different practices) and writes nothing; one problem anywhere and nothing is written anywhere. Without `--dry-run` it adds the keys a laboratory lacks and updates the rows the file wrote; it never deletes, and it never touches a synonym a person added, edited or removed in the panel (ADR 0098): it lists those whose file row differs (««TSH»: el panel dice T4L; el archivo dice TSH», «quitado en el panel»), so the file can be brought in line in a PR. The bot sees the new studies within 10 minutes (table cache) or after a restart.

**Loading a laboratory's first particular price list** (`scripts.seed_practice_prices`, ADR 0096, 0097): only for a laboratory with no list yet (production, a new laboratory, a laptop); afterwards an admin keeps the list in «Configuración → Precios» and the script refuses, with nothing written. The CSV (`estudio;abrevs;precio`, abbreviations joined by `+`; extra columns ignored) must be in the deployed image, so commit it under `data/` and let it deploy first. Then, in a real terminal:

```bash
railway ssh --service api --environment staging -- 'cd /app && .venv/bin/python -m scripts.seed_practice_prices --tenant dralorenzatti --file data/practice_prices_dralorenzatti.csv --valid-from 2026-03-07 --source "VALORES PARTICULARES MARZO 2026.xlsx" --dry-run'
```

Prices are each laboratory's own: `--tenant` is required, and the laboratory needs a catalog. A row with empty `abrevs` is a study still to map (the laboratory has not confirmed its practice): it is loaded and shown in «Configuración → Precios» as «Falta confirmar», and the bot never quotes it (ADR 0097). One problem (an abbreviation not in the catalog, an unreadable price, two rows with the same study name or the same practices) and nothing is written. Without `--dry-run` it writes the list. The bot sees it within 10 minutes (table cache) or after a restart. A laboratory that already has a list is refused, dry run included, so the panel's edits are never undone; a new list from the laboratory, a corrected price or a confirmed practice is entered in «Configuración → Precios».

**Loading a laboratory's first preparation texts** (`scripts.seed_study_preparations`, ADR 0108): same rule as prices — only a laboratory with no preparations yet; afterwards «Configuración → Preparaciones» keeps them and the script refuses with nothing written. The JSON (`title`, `body`, `abrevs`; other keys ignored) must be deployed first. Then, in a real terminal:

```bash
railway ssh --service api --environment staging -- 'cd /app && .venv/bin/python -m scripts.seed_study_preparations --tenant dralorenzatti --dry-run'
```

A preparation with empty `abrevs` is pending: loaded, shown as «Falta confirmar», never sent. One problem (an abbreviation not in the catalog, two preparations with the same title or the same practice) and nothing is written. The closings quote them within 10 minutes (table cache) or after a restart.

**Cancelling a deployment** — neither the CLI nor the MCP has it; the GraphQL mutation `deploymentCancel(id)` with the CLI's token works.

**Meta stops delivering webhooks** — see `docs/development.md` «Gotchas that cost us time» (re-subscribe the WABA).

## Slack: operator reports (ADR 0086)

Slack setup:
- Workspace «LabAgent».
- App `labo-agent`, whose bot user is **`@laboagent`** (scope `chat:write`).
- One channel per environment, so staging noise stays out of production. Every summary also starts with `[staging]` or `[production]`.

**Where it stands (2026-10-19):**

| Environment | Channel | Variables | State |
|---|---|---|---|
| Staging | `#labo-reportes-staging` (`C0C9SE44P9D`) | all three set | `slack_configured=true` |
| Production | none yet | none | reports are saved but not posted |

**New environment or new workspace:**

1. **Create the app.** At <https://api.slack.com/apps>, **Create New App** → *From scratch*. Slack may then show a «… is ready!» screen with Slack CLI steps (`slack login`, `slack create`, `slack run`). Ignore them: they are for apps with their own server. Go to **Go to App Settings**.
2. **Get the token.** In **OAuth & Permissions** → *Bot Token Scopes*, `chat:write` is enough. Add it if it is missing, then **Reinstall to Workspace**. Copy the *Bot User OAuth Token* (`xoxb-…`) from *OAuth Tokens*. The *App Credentials* (client and signing secrets) are not used.
3. **Invite the bot to the channel.** In the channel, run `/invite @laboagent`. The channel id is at the bottom of *channel details* (`C…`).
4. **Set the variables in Railway** (service `api`, the environment).
   - The token: copy it, then run `pbpaste | railway variable set SLACK_BOT_TOKEN --stdin --service api --environment <env> --skip-deploys >/dev/null && echo ok`. It never reaches a chat or the shell history.
   - The others the same way, or with `railway variable set KEY=value`: `SLACK_REPORTS_CHANNEL` (the id, not `#name`) and `ADMIN_UI_PUBLIC_URL` (staging: `https://api-staging-abb9.up.railway.app/admin-ui/`).
   - `--skip-deploys` leaves them for the next deploy. The boot log line `startup` then shows `slack_configured=true`.
5. **Check without printing the token.**
   - Token: `railway run --service api --environment <env> -- sh -c 'curl -s -X POST https://slack.com/api/auth.test -H "Authorization: Bearer $SLACK_BOT_TOKEN"'` must answer `"ok":true` with the team and the bot.
   - The whole flow: report a conversation from the console. The summary appears in the channel, with the transcript in its thread.
   - If it fails: `last_error` of the `failed` `slack_report` item says why, e.g. `slack refused: invalid_auth` / `channel_not_found` / `not_in_channel` / `invalid_blocks`. A failed item is not retried, so fix the cause and report again.

## Slack: failure alerts (ADR 0095)

Slack is the developers' channel: failures only, never notices for the laboratory. Same bot (`@laboagent`), one alerts channel per environment.

| Environment | Channel | Variable | State |
|---|---|---|---|
| Staging | `#labo-alertas-staging` (`C0CAZL75D29`) | `SLACK_ALERTS_CHANNEL` set (2026-10-21) | live on the next deploy; a test post from the bot went through |
| Production | `#labo-alertas` (`C0CB30KDULE`) | `SLACK_ALERTS_CHANNEL` set (2026-10-21); `SLACK_BOT_TOKEN` and `ADMIN_UI_PUBLIC_URL` still missing | off until the token is loaded |

1. Create the channel and `/invite @laboagent`; copy its id (`C…`) from *channel details*.
2. `railway variable set SLACK_ALERTS_CHANNEL=<id> --service api --environment <env> --skip-deploys`. On the next deploy the `startup` line shows `slack_alerts_configured=true`.
3. What arrives: «Una tarea de la cola se dio por perdida», «WhatsApp rechazó un mensaje» (an expired token says so), «Anthropic rechaza la cuenta» (no credits, a bad `ANTHROPIC_API_KEY` or a model we may not use: no order is read and no turn answered until it is fixed), «La cola está trabada» / «La cola volvió a andar». Each with `[staging]` / `[production]`, the laboratory and a console link; never the patient's data. One per kind every 15 minutes, then «+N iguales».
4. If one does not arrive: the `slack_alert` item's `last_error` (e.g. `not_in_channel`), or `alert.held` in the logs (grouped on purpose). The stuck-queue watch posts directly: `queue_watch.post_failed` in the logs.

Without code, in each tool:
- **Railway → Slack** (configured 2026-10-21): project *Settings → Webhooks* holds an *Incoming Webhook* of the `labo-agent` Slack app pointing at `#labo-alertas`, for *Deployment Failed / Crashed / OOM Killed*, *Volume Alert* and *Monitor Triggered*, every environment (Railway names it in the message). The webhook URL is a secret: it lives only in Slack's app page and Railway.
- **CI → Slack** (configured 2026-10-21): the `notify-failure` job in `.github/workflows/ci.yml` posts «[CI] Falló el CI en main» to `#labo-alertas` when a blocking job fails on a push to `main` (Railway then does not deploy that commit). It uses the repository secret `SLACK_BOT_TOKEN` (the same bot token, set with `railway variables … --json | … | gh secret set SLACK_BOT_TOKEN`, never printed) and the repository variable `SLACK_ALERTS_CHANNEL`. Without them it posts nothing. No GitHub app in Slack is needed.
- **Sentry → Slack** (errors with stack traces): not set up (Mariano, 2026-10-21). The code already forwards errors to Sentry once `SENTRY_DSN` exists (ADR 0092).

Sentry receives every `error` / `exception` log line, the worker's and the sweeper's included, tagged `log_event` with the line's name (`outbox.dead_letter`, `outbox.give_up_failed`, `desk.tool_failed`, `desk.model_account_refused`, `case_expiry.failed` …), so an alert rule can filter on that tag. What reaches Sentry and Langfuse is redacted (ADR 0092): numbers show as `[num]` / `[tel]` and the order's patient fields as `[redacted]`; look a case up by its conversation id in the panel for the real values.

## Home visits in staging (ADR 0107)

- Configure: log in as an admin of the laboratory → «Configuración → Agendas» → «Nueva agenda». Sede (when there are several), «Dirección de salida» → «Ubicar» (Georef; pick the result), tramos, obras sociales sin cargo, horarios. Only one home-visit agenda can be active.
- Watch: «Reservas» (calendar icon in the header, `#/reservas?dia=YYYY-MM-DD`) lists a day's visits; Mover/Cancelar never message the patient.
- Georef is public (`GEOREF_URL`, default `https://apis.datos.gob.ar/georef/api`); when it is down the bot hands home visits off.
- Golden: the `home_visit_*` scenarios activate labdemo's «Golden: domicilios» agenda only while they run and use a fixture Georef.

## LabWin TXT (ADR 0109)

Nothing is written to a laboratory's LabWin. A closed order waits in its sede's queue; in the panel, «Archivos LabWin» lists each sede's queued orders (held ones with their reason: a practice or insurer without its LabWin code) and the files already generated. «Generar archivo» numbers the sede's ready orders, stores the TXT in the bucket and offers it for download; the laboratory imports it in LabWin. A held order goes out in a later file once its code is set (catalog abbreviation, or the insurer's code in «Obras sociales»). A laboratory without `labwin_txt` in its tenants file cannot generate files.

## Golden conversations

`python -m scripts.golden` drives turns itself against the **local** Postgres and costs credits (real model). Ask before running; prefer `--only <scenario>` for what a change touched.

- **Stop any local `uvicorn app.main:app` first.** Its in-process outbox worker claims the golden's turns on the same database and produces random failures (`StaleTurn('version 10 != 9')`, a few scenarios red).
- The harness drains the queue ignoring due times, so deferred notices (the 8 s «estoy registrando») still show in its transcripts.
- Setup and flags: `docs/development.md` «Golden conversations».

## Vision on real orders in bulk

`python -m scripts.order_eval` reads a folder of order photos/PDFs the way a WhatsApp photo is read (vision → `check_practices` against `data/nomenclador_labdemo.csv` + `data/practice_aliases_labdemo.csv` → strict `match_insurer`) and writes `<folder>/_eval/report.html` plus `unresolved_aliases.csv` (`escrito;abrevs`, ready to fill and load with `scripts.seed_practice_aliases`). Nothing is written anywhere else. Vision costs credits — ask first.

1. Put the orders in a folder **outside the repo** (they are real patient data; never commit them).
2. Optional: a snapshot of staging's coverage list, read-only, in a real terminal:

   ```bash
   railway ssh --service api --environment staging -- 'cd /app && .venv/bin/python -c "
   import asyncio, asyncpg, json, os
   async def main():
       c = await asyncpg.connect(os.environ[\"DATABASE_URL\"].replace(\"+asyncpg\", \"\"))
       await c.execute(\"SET default_transaction_read_only = on\")
       rows = await c.fetch(\"SELECT e.name, e.acronym, e.labwin_code, e.mutual_code FROM coverage_entries e JOIN tenants t ON t.id = e.tenant_id WHERE t.slug = \$1 ORDER BY e.position\", \"labdemo\")
       print(json.dumps([dict(r) for r in rows]))
   asyncio.run(main())
   "' > ~/ordenes/_coverage.json
   ```

   Without it the report leaves the insurer unchecked.
3. Pilot, then the rest. The key comes from staging; the script refuses to run with Langfuse keys set (parsed orders carry names and DNI):

   ```bash
   railway run --service api --environment staging -- env LANGFUSE_PUBLIC_KEY= LANGFUSE_SECRET_KEY= \
     DATABASE_URL=postgresql+asyncpg://x@localhost/x \
     uv run python -m scripts.order_eval --orders ~/ordenes --coverage ~/ordenes/_coverage.json --limit 10
   ```

   Drop `--limit` for the whole folder. Each read is cached by file content in `_eval/cache/`, so the full run pays only for new files, and `--dry` (no key needed) re-scores everything for free after the synonyms or the matcher change. `--refresh` reads again (after a vision prompt change).

The run prints the vision calls and tokens (`_eval/usage.json` adds them up across runs). Open `report.html` in a browser; the PDFs show inside it because the page links them by relative path. Portal scans can be cleaner than a patient's WhatsApp photo: read the numbers as an upper bound.

### Downloading a batch from the laboratory's portal

The laboratory's document portal (DigiDocFinder; URL in Mariano's hands, not in the repo) holds the scanned orders. The laboratory agreed to bulk downloads for testing. There is no API: the browser does it, in Claude in Chrome.

1. Mariano logs in himself in a tab of Claude's tab group (credentials are never typed by the agent) and opens «Repositorio General» (~125,000 documents; the list takes a minute).
2. Each row calls `decryptSelectedFile(<id>)`: `POST fileDecrypt.php {idFile, userToken: globalToken}` writes the decrypted PDF to `documento<globalToken>.pdf`, which the page then loads. Only that call is used — never `callAction` / `workFlowAction.php` (they move documents in the laboratory's workflow).
3. Only recent documents still have their file (ids ≥ ~115,000; older ones answer «No such file» and an empty PDF). Pick N random ids in that range, one at a time with a pause of ~1 s, keep the bytes in page memory, pack them into one `.tar` and add a button for Mariano to click (Chrome blocks a download without a user gesture). Name files `<id>_<scan name>.pdf`, never with the token.
4. Untar into `~/Desktop/ORDENES_LOTE_<n>` (outside the repo), check every file is a PDF and none repeats an earlier batch (sha256), then run `scripts.order_eval` as above.

The auto-mode classifier may stop the in-page script mid-batch; Mariano approves it in `/permissions` (recent denials) for that one action.

For a one-off call on a single file, `LLMProvider.extract_order` with staging's key and nothing else live:

```bash
railway run --service api --environment staging -- env LANGFUSE_PUBLIC_KEY= LANGFUSE_SECRET_KEY= \
  DATABASE_URL=postgresql+asyncpg://x@localhost/x uv run python <script>
```

## Operator panel screenshots without a backend

For before/after screenshots of `admin-ui/` changes at identical fixtures:

1. `cd admin-ui && npx vite --port 5173`
2. In Playwright, intercept the API — `page.context().route(/\/admin\/(?!-ui)/, …)` — and fulfil `/admin/portal` (login name and logo), `/admin/session`, `/admin/sedes`, `/admin/conversations`, `/admin/conversations/{id}` and `…/messages` with fixtures; for configuration also `/admin/config/summary`, `/admin/config/coverage`, `/admin/config/practices`, `/admin/config/practice-aliases` and its nomenclator search `…/practice-aliases/nomen` (shapes in `admin-ui/src/lib/coverage.ts` and `practices.ts`); for «Mi perfil» `/admin/profile` (`admin-ui/src/lib/profile.ts`); for «Usuarios» `/admin/config/operators` (`admin-ui/src/lib/operators.ts`, needs `role: "admin"` in the session). A 403 on `/admin/session` shows the login; `must_change_password: true` in it shows «Elegí tu contraseña».

## Permission tests

`uv run --group test pytest -q` with the docker compose Postgres up (ADR 0088). They cover the panel's permissions, laboratory isolation over every panel route (`tests/test_isolation.py`) and the WhatsApp webhook (`tests/test_webhook.py`); none calls the model, Meta, S3 or LabWin. They use their own database `labo_agent_test` and truncate it before every test; `TEST_DATABASE_URL` overrides it but must be local and contain `test`. CI runs the same command against a Postgres service, after `alembic upgrade head` and `alembic check` on that empty database. `alembic check` fails when `app/models.py` and the migrations disagree (an index or column in one and not the other); to see it before pushing, run it against a migrated local database: `DATABASE_URL=postgresql://postgres:postgres@localhost:5432/labo_agent_test uv run alembic check`. CI also typechecks the operator SPA (`cd admin-ui && npm ci && npx tsc --noEmit`), the same check Railway's build runs. Running them is agreed with Mariano like any test work (AGENTS.md).

## Locked-out admin

A login answering «Demasiados intentos» is the throttle (ADR 0087): 5 failures of a username from one IP, 10 of a username from any IP, or 30 from one IP; it frees itself 15 minutes after the failures stop; locally `DELETE FROM login_attempts` clears it.

The env-seeded demo admin (`ADMIN_UI_USERNAME`) gets back in through the seed: set a new `ADMIN_UI_PASSWORD` and run `python -m scripts.seed_tenants` (every deploy runs it). It rehashes the password, re-enables the row and clears any forced change (ADR 0085). Do not point `ADMIN_UI_USERNAME` at another laboratory's admin: the seed re-homes that row onto `labdemo`. Anyone who forgot their password, admins included, gets a new temporary one from another admin of their laboratory («Configuración → Usuarios»); only a laboratory whose every admin is locked out needs the seed (demo admin) or `app.admin.passwords.hash_password` on a row.
3. The Playwright sandbox has no global `URL`: parse paths with a regex. It writes only under the repo, in `.playwright-mcp/` (gitignored); delete it when done.

Mariano reviews UI work from these screenshots, one increment at a time. React edits still go through React Doctor (`.cursor/rules/admin-ui.mdc`).

## Add a laboratory to staging

Every laboratory keeps a staging tenant with the slug it will have in production; the WhatsApp number is lent (ADR 0089).

1. **Tenant.** Add it to `tenants.staging.json`: `id` (the slug, never changed), `name`, `portal_name`, `assistant_name` (empty: the welcome says «Soy el asistente virtual con Inteligencia Artificial del <name>»), its sedes (`id`, `name`, `address`, `opening_hours`), `wa_numbers: []` and, once the laboratory says how it numbers, `labwin_txt` (ADR 0109; without it orders are queued but no TXT can be generated). Push; the pre-deploy seed creates it.
2. **First admin.** Nobody can create it from the panel, so: `railway ssh --service api --environment staging -- python -m scripts.create_admin --tenant <slug> --username <usuario> --display-name "'<nombre>'"` (`railway ssh` re-joins the command for the remote shell, so a name with spaces needs the inner single quotes). It prints a temporary password once; the console asks for a new one on the first login.
3. **Data.** Catalog (`scripts.seed_practices --tenant <slug>`), coverage («Configuración → Obras sociales» import, `scripts.import_coverage <slug> --json`, or `--from-tenant <other slug>` to copy a tenant's current list when both are the same laboratory, as `dralorenzatti` and `labdemo` are), synonyms (`scripts.seed_practice_aliases`: every laboratory gets the same file; `--tenant <slug>` for the new one only). It can now be checked through the panel, golden and `scripts.order_eval`.
4. **Lend the chip.** Move the chip's entry (`phone_number_id` `1385697831284957`) from the laboratory that has it to the new one's `wa_numbers` and push. A number listed by two laboratories stops the seed. The previous laboratory keeps its conversations; whoever writes to the chip now starts one under the new laboratory.
5. **Check.** Write to the chip from a phone; the welcome must name the new laboratory. Its people test from their own phones.
6. **Panel URL.** Give it a Railway domain on the `api` service (`<slug>-staging.up.railway.app`, Settings → Networking) and list it in its `portal_hosts`: the login on that URL shows the laboratory's name (ADR 0084). Keep `api-staging-abb9` as is: Meta's webhook and Slack's links point at it.
