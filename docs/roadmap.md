# Roadmap

Each phase ends with its exit criteria met and **review with Mariano before moving on**. Never start a phase without explicit OK. Within a phase: small, reviewable increments, each reviewed before the next.

Status legend: ☐ pending · ◐ in progress · ☑ done

## ☑ F0 — Foundations (closed 2026-08-08 — see `docs/phases/F0.md`)

Scaffold per `docs/architecture.md`; Pydantic Settings (tenants/sedes, feature flags, `DRY_RUN`); Postgres + Alembic schema per `docs/database.md`; WhatsApp webhook (verify + receive) answering 200 fast and persisting to `messages` with dedupe; outbox + consumer worker; outbound text via Cloud API; `structlog` + Sentry + Langfuse wired; `mock_labwin` per `docs/labwin-api.md`; local environment documented in README.

**Out of scope:** any business logic, LLM in the flow.
**Exit criteria:** a WhatsApp message comes in, persists exactly once even if Meta retries, and a fixed reply goes out through the outbox. Dedupe and outbox-cycle tests. — ☑ **met with live traffic on 2026-08-08**: a real message to the Meta test number was answered autonomously within the same second (staging, end to end).

Increments:
1. ☑ Repo scaffold + config (commit `ae142c3`)
2. ☑ DB schema + Alembic + repositories (FSM domain, 7 tables, migration `231bacd0a443`)
2b. ☑ Railway provisioning: staging + production envs, Postgres + app service each, pre-deploy migrations, no local DB (ADR 0002)
3. ☑ Webhook (verify + signed receive) + inbound pipeline with dedupe + outbox worker + Cloud API text send
4. ☑ mock_labwin (full contract, verified against every PDF example) + README local env + phase closeout. **Langfuse deferred to F1** — no LLM call exists yet, so wiring it here would be an unverifiable client that traces nothing; it belongs with `LLMProvider`.

## ☑ F1 — General queries + handoff net + panel (closed 2026-08-08 — see `docs/phases/F1.md`)

LLMProvider (Haiku) with institutional system prompt **and Langfuse tracing (carried over from F0)**; answers about hours, sedes, addresses and coverage conditions **quoted verbatim** from the coverage sheet; Google Drive/Sheets integration + TTL cache (real coverage sheet, mock studies sheet in final format); FSM with `CONSULTA_GENERAL`, `DERIVADO_HUMANO`, `CONTROLADO_POR_HUMANO`; unsupported message types (audio, sticker, location → friendly reply or handoff); `/admin/*` endpoints + Retool panel: list conversations with state, live history, take control, write as human, return control.

**Exit criteria:** an operator can intercept any conversation from Retool and the LLM goes silent until control returns; no possible input leaves a patient without a reply. — ☑ **met, confirmed by Mariano on 2026-08-08** (panel in use, takeover/return control verified live, ADR 0006 fix re-verified mid-conversation).

Increments:
1. ☑ LLMProvider (Haiku, structured output via `messages.parse`) + institutional system prompt + Langfuse tracing with phone-number masking. Live-verified 2026-08-08: 3 real Haiku calls, traces audited in Langfuse via `langfuse-cli` (model, tokens, cost, session_id, tenant tag, masked phone all present). Langfuse skill installed at `.claude/skills/langfuse`.
2. ☑ KnowledgeProvider (Google Sheets via `google-auth` self-signed JWT + httpx) + in-memory TTL cache (expired cache + Sheets down → `KnowledgeUnavailable`, stale data never served); tolerant Spanish header aliases matched against the real sheet's headers (typo included); normalized insurer/study lookup. Live-verified 2026-08-08 against the real coverage sheet (87 insurers; sheet already carries a partial `Código LabWin` column → assumption #4 note). Studies: local mock CSV `data/studies_mock.csv` in the final format (`STUDIES_SHEET_ID` switches to Sheets, no code change). `tenants.json`: 3 sedes with clearly-marked test data pending real info.
3. ☑ FSM wired into `InboundService` (two-transaction flow, ADR 0005): CONSULTA_GENERAL loop, verbatim coverage quoting, DERIVADO_HUMANO on any failure or `pedir_humano` intent, silence in human states, takeover race closed by Tx2 re-check, image/audio/sticker fixed replies. `handoff.py` (derive/take/return) ready for the admin increment. 19 integration tests green. Deployed to staging 2026-08-08; live-tested by Mariano.
   - **Bug found and fixed same day (ADR 0006):** a real "¿Atienden PAMI?" mid-conversation derived to a human instead of answering. Root cause: replaying prior assistant turns as plain prose while this turn's output was grammar-constrained to JSON made the model loop on whitespace until `max_tokens` (~5% of calls — reproduced 19/20 failing before, 20/20 passing after, against the exact failing conversation). Fixed by replaying assistant history in the same JSON shape the grammar demands, plus an explicit LLM call timeout (25s) and one retry on unparsable output. The safety net itself worked correctly throughout — no patient was left without a reply. **Fix re-verified live by Mariano on 2026-08-08.** Staging test conversations were reset by hand against the database back then; that is now the `/reset` command (ADR 0016).
4. ☑ `/admin/*` endpoints (static bearer token) + Retool panel — closed 2026-08-08. Backend endpoints (`app/admin/router.py`) were already in place and deployed; this increment added `messages.source` (agent|human, ADR 0007) so the panel can tell the agent's replies apart from the operator's, plus the Retool panel itself: app **"Panel de Conversaciones"** (https://labagent--panel-conversaciones.retool.app) consuming `/admin/*` against staging — conversation list with state filter/search, stats, live history, take/return control, write-as-human, 5s/3s polling, browser notifications, light/dark. Built via the Retool MCP (had to set the org's preferred app-builder model to Claude Sonnet 4.6 — the Free-plan default, Claude Opus, is unavailable). **Known follow-ups:** the admin token is currently hardcoded in the Retool backend functions (resource-level headers don't persist via MCP) — move to a Retool config variable when convenient; production `ADMIN_API_TOKEN` still unset.
4b. ☑ Security hardening + tolerant coverage (ADR 0008) — closed 2026-08-08. **Prompt-injection:** deterministic pre-LLM detection in `app/services/security.py` (instruction-override / data-exfiltration / output-coercion patterns, accent-insensitive); a hit answers a fixed cordial refusal and never calls the LLM and never escalates (the model cannot reach patient data — CLAUDE.md §2.1; the risk is reputational). System prompt hardened with a security block. **Tolerant coverage:** `get_coverage` falls back to an unambiguous prefix match, so "PAMI" resolves to the sheet's curated "PAMI UGL X - XXXVII" row and its verbatim conditions get attached again (the sheet stays untouched — the lookup was the bug, not the data). Ambiguous prefixes return None. 106 tests green; deployed to staging; live-verified against the real sheet (PAMI → conditions; injection phrase → detected; "Atienden por PAMI?" → not blocked).

## ☑ F2 — Order interpretation + coverage (closed 2026-08-10 — see `docs/phases/F2.md`)

Image reception (Meta media download → S3 bucket); Sonnet vision extraction to structured JSON (`extraction`): patient, document, insurer, credential, doctor, practices; insurer matching against the coverage sheet (exact → prefix → fuzzy; ambiguity → the code offers candidates); staged post-order flow (coverage → sede → dni → closing); real LabWin reads (patient lookup by `TipoDoc`+`HClin`) best-effort through the provider.

**Out of scope:** any LabWin write. **Gates and the coverage ↔ `ObraSoc` cross-reference moved to F3** (Mariano's call 2026-08-10; they never blocked the patient flow).
**Exit criteria:** real order photo → correct extraction JSON on test cases; coverage reported quoting the sheet; the patient follows a deterministic staged flow to "acercate a [sede]". — ☑ **met live on 2026-08-10**: real Bristol Medicine order photo extracted, matched and reported verbatim end to end.

Increments:
1. ☑ Media pipeline + vision extraction skeleton (ADR 0009): `download_media` (Meta two-step), `MediaStorage` (Railway bucket, S3-compatible, derived keys — `messages` stays append-only), `OrderExtraction` domain model, `LLMProvider.extract_order` (Sonnet, structured output, image never traced), `ExtractionService` persisting `orders.extraction`. Live vision smoke test with a synthetic order.
2. ☑ Coverage matching + first flow: image → ack (Tx2) → extraction → outcome (Tx3, ADR 0005 re-check). `services/coverage.py` exact → prefix → fuzzy (stdlib `difflib`); exact hits on a *shared* acronym offer candidates instead of guessing (bug caught by tests: the sheet keeps "OSDE" on every plan).
3. ☑ Order-intent invite + sober tone (F2.3): `services/order_intent.py` deterministic detection invites the photo and moves to `ESPERANDO_ORDEN`; prompt bans emojis, tone of an Argentine lab admin.
4. ☑ Latency fix (F2.4): `preprocess_image` downscales to ≤1600px JPEG before vision (12MP photos made Sonnet take ~90s); vision timeout → 120s.
5. ☑ Staged post-order flow (F2.5, ADR 0010): never recite the order back; coverage → sede (if undefined) → dni (if the order lacks it, validated against LabWin, best-effort) → closing "acercate a [sede]" with verbatim conditions. `LabWinProvider` read-only.

**Known gap, accepted for F2:** process death between ack and extraction outcome leaves an ack without a result — F3 moves the pipeline behind the durable outbox.

## ◐ Operator panel redesign (cross-cutting, started 2026-08-10)

Rebuild of the Retool panel (F1 increment 4) against a Claude Design mock: a dense
three-pane console — queue prioritised by waiting time, thread with distinct identity
per sender (patient / bot / operator), and a dossier showing the extracted order.
Replaces the generic shadcn-styled list with something that answers the operator's
actual question: *who do I attend first, and why is it stuck?*

Increments:
1. ☑ Read surface in `/admin/*` (ADR 0014) — **verified live against staging 2026-08-10**.
   `conversations.state_changed_at` (new column, stamped in `set_state`): the queue sorts by
   waiting time and `updated_at` was unusable for it, since every inbound message bumps it.
   `GET /admin/conversations` gains `sede_name`, `created_at`, `state_changed_at`,
   `patient_name`, `labwin_failed`, all joined into the existing LATERAL query (no N+1).
   New: `GET /admin/conversations/{id}` (dossier: sede, order extraction verbatim, LabWin
   state, error of a failed write), `GET /admin/sedes`, and `GET /admin/media/{message_id}`
   → JSON with a 5-minute presigned URL (not a 302: `<img>` cannot send the bearer header).
   The media key is *derived*, not stored: `media_ref`
   holds Meta's media id (ADR 0009), so the reader rebuilds `{tenant}/{wa_message_id}{ext}`
   and probes the known extensions, because the mime type is persisted nowhere.
   Live check: real Bristol Medicine conversation → dossier returns the full extraction;
   media endpoint serves the patient's actual order photo (JPEG 720×1280).
   Tests written but **not run** (per Mariano's instruction to coordinate tests first).
2. ◐ Retool UI rebuild — in progress in thread "Rediseño panel operador (consola densa)"
   on app `58d07668`. Step 1 (data layer + the admin token de-duplicated into
   `backend/conversations/config.ts`) ☑. Steps remaining: layout shell + design tokens,
   queue grouping/sort, thread + composer, dossier.

**Deliberately not built:** validation gates, structured coverage and patient history are in
the mock but have no data source (nothing writes `orders.validated_data`; coverage is computed
transiently; there is no patient table). They are omitted, not stubbed — see ADR 0014.

## ◐ Deploy pipeline (cross-cutting, started 2026-08-12 — ADR 0015)

Replaces hand-run `railway up` uploads, which recorded no commit: the deployment
history showed `-` for every row, so what staging ran was unanswerable and a rollback
meant rebuilding a tree by hand.

1. ☑ Reconciled `main` with `origin/main` (they had diverged: the F3 work sat on the
   remote while two panel commits sat locally, and staging ran the remote — the Retool
   rebuild expected the JSON media response the local commit introduced). The
   operator-panel ADR was renumbered 0011 → **0014**, since F3 had already published its
   own 0011–0013.
2. ☑ `railway.json` (builder, `alembic upgrade head` pre-deploy, start command,
   healthcheck, watch patterns) and `DATABASE_URL` as a reference variable, with
   `Settings` normalising Railway's `postgresql://` onto the asyncpg driver.
   **Verified live on staging**: pre-deploy connects and the app boots.
3. ☑ Ruff rule set pinned (it was implicit, so a ruff upgrade silently changed what
   "clean" means), `migrations/versions` excluded from lint *and* format so an
   autogenerated migration cannot block a deploy, tree normalised in a separate
   mechanical commit, and a ruff-only GitHub Actions workflow added.
4. ◐ Repo connected to the `api` service — **verified live**: pushes to `main` now create
   deployments carrying their commit SHA, and documentation-only ones are `SKIPPED` by the
   watch patterns. Wait for CI enabled by Mariano from the dashboard (no API for it).
   Caveat: the trigger branch could not be set through the API either, so Railway follows
   the repo default (`main` — correct, but by fallback, and production will have to be
   connected from the dashboard). **Still unexercised:** a push touching a watched path,
   which is what would show the gate holding a deploy in `WAITING` and the build running
   from a git checkout. The build config itself is proven, by two `railway up` deploys on
   the same `railway.json`; the first real code push closes the gap.

**Production stays disconnected on purpose.** It is a shell — 3 variables, F0-era code,
and Meta's single test number points its only callback URL at staging. It gets wired as
F3 prep, following the runbook in ADR 0015, and will deploy from a `production` branch.

**Tests excluded from CI on purpose:** the suite runs against the staging Postgres and
recreates `labo_agent_test` there (ADR 0002), so it would need database credentials in
GitHub secrets and would collide with a local run.

## ◐ Dev tooling: `/reset` command (cross-cutting, 2026-08-12 — ADR 0016)

Retires the manual, destructive database edit that resetting a staging test conversation
used to require. A tester types `/reset` in the WhatsApp thread and the conversation goes
back to a first-contact state: `outbox` → `labwin_writes` → `orders` → `messages` purged
in that order (no FK in this schema cascades), then `conversations` reset in place
(`INICIO`, empty context, no sede, fresh `state_changed_at`). The row survives deletion on
purpose — the outbox worker's `append_outbound` has an FK to it, so dropping it would
break the confirmation the reset sends.

Intercepted in `handle()` ahead of the `HUMAN_STATES` return, because `DERIVADO_HUMANO` —
the state testers land in most — never reaches `_decide`. Gated by
`environment != "production"`; when off, the text is an ordinary message (never an
"unauthorized" reply, which would advertise the command).

Scope is wider than the two tables originally asked for, and not by choice:
`orders.wa_message_id` and `messages.wa_message_id` are independent UNIQUE keys over the
same value, so purging one without the other makes a re-sent photo either return the stale
extraction or get swallowed by the dedupe gate.

**Also fixes a latent production bug:** `_replay_history` did not drop leading `assistant`
turns, which the Messages API rejects with a 400. Post-reset that was guaranteed (the only
surviving row is the outbound confirmation) and it is already reachable today, since
`recent_history` is a sliding window of 20 that can open on an assistant turn.

**Tests written? No — not written and not run** (Mariano's rule); coverage to coordinate:
exact trigger matching, flag off → normal flow, purge from `DERIVADO_HUMANO`,
`state_changed_at` refreshed when already in `INICIO`, `_replay_history` with a
history that starts on `assistant`.

**Live verification against staging pending**, including two checks that are easy to skip:
after the reset, a plain "hola" must get a normal answer (that is what proves the
`_replay_history` fix — without it the first message post-reset derives to a human); and
with the flag off, `/reset` must draw an ordinary LLM reply, not silence and not an error.
The second is the only assertion in the feature that protects a patient rather than a
tester.

## ☐ F3 — Autonomous order creation

Full flow: extraction → **gates** (report-only `gates.py` against `Nomen`/`ObraSoc`) → ask patient for missing data → sede choice → **summary + patient confirmation** → `POST /Pacientes` (via outbox, audited in `labwin_writes`) → confirmation with protocol number. POST failure handling: no blind retry (verify existence before retrying); any unrecoverable failure → `DERIVADO_HUMANO` with a message to the patient. First against `mock_labwin` and in `DRY_RUN` against prod; the switch to real writes is flipped manually by Mariano.

**Carried over from F2 (Mariano's call 2026-08-10):** gates in report-only mode and the one-off coverage ↔ `ObraSoc` cross-reference script (assumption #4; the sheet already carries a partial `Código LabWin` column).

**Exit criteria:** end-to-end order against the mock with full audit; zero writes without patient confirmation; zero duplicates under simulated webhook and outbox retries.

Increments:
1. ◐ Durable extraction pipeline (ADR 0011): `order_extract` outbox item enqueued atomically with the ack; the worker runs the pipeline outside the claim transaction and applies the outcome (order row + FSM + reply) atomically; `orders.wa_message_id` UNIQUE (create-or-reuse) makes retries idempotent. Closes the F2 ack-without-outcome gap. **Tests written but not run yet** (Mariano's rule) — `test_order_flow.py` rewritten around the durable outbox (`worker.run_once()` drains the outcome), `test_extraction_service.py` now DB-free phase-A unit tests, `test_repositories.py` gains `create_or_reuse` idempotency.
2. ◐ Gates + validated_data (ADR 0012): `LabWinProvider.fetch_table` (path form); pure `services/gates.py` maps practices→`Nomen`, insurer→`ObraSoc` (via the sheet's `labwin_code`), doctor→`NumMedico`; critical findings (unknown practice, missing/unmapped `labwin_code`, photo orders not accepted) → `DERIVADO_HUMANO`; unavailable tables block. Output persisted in `orders.validated_data`. **Also fixes a latent F2 bug**: settlement facts (`order_coverage`, `order_document_number`) now persist to `conversations.context` across flow steps. **Tests written but not run yet** — `test_gates.py` (pure), flow gate tests with a fake reader.
3. ◐ Durable order write (ADR 0013): minimal patient confirmation (`ORDER_CONFIRM_ASK`, state `CONFIRMACION_PACIENTE` with `pending_question="confirmar"`) → durable `labwin_create_order` outbox item → `services/intake.py` builds the `POST /Pacientes` payload → verify-then-create (no blind retry) → outcome atomically audits `labwin_writes` + sets `orders.labwin_numero`/status → `CONFIRMADA` with protocol number. `DRY_RUN` logs the write and closes without a number. **Tests written but not run yet** — write flow tests (confirm/decline/unclear/failure/retryable-retry/dry-run), `test_intake.py` (pure), provider POST + verify tests, `get_sede` repository test.

## ☐ F4 — Invoice & payment link (design only, implementation deferred)

Extension points ready: reserved FSM states (`ESPERANDO_PAGO`, `PAGO_CONFIRMADO`), `orders.payment_status` / `orders.invoice_ref`, generic WhatsApp document sending in the provider. **Do not implement Mercado Pago or invoicing.**

**Exit criteria:** adding payments later requires no schema migration and no changes to the existing FSM — only filling the extension points.

## ☐ F5 — Results over WhatsApp

Results via `/novedades` and/or document lookup; identity validation (document + partial phone match, criterion to close with the client); PDF delivery (`PDFBase64`) only for `Completo` protocols; fan-out across sedes depending on the pending answer in `docs/assumptions.md` #1.

**Exit criteria:** a patient with complete results receives them; a patient without results or with doubtful identity gets a clear message or a handoff.
