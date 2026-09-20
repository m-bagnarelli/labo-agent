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

LLMProvider (Haiku) with institutional system prompt **and Langfuse tracing (carried over from F0)**; answers about hours, sedes, addresses and coverage conditions **quoted verbatim** from the coverage sheet; Google Drive/Sheets integration + TTL cache (real coverage sheet, mock studies sheet in final format); FSM with `CONSULTA_GENERAL`, `DERIVADO_HUMANO`, `CONTROLADO_POR_HUMANO`; unsupported message types (audio, sticker, location → friendly reply or handoff); `/admin/*` endpoints + operator panel: list conversations with state, live history, take control, write as human, return control. The panel is the in-house SPA at `/admin-ui/` (ADR 0027).

**Exit criteria:** an operator can intercept any conversation from the panel and the LLM goes silent until control returns; no possible input leaves a patient without a reply. — ☑ **met, confirmed by Mariano on 2026-08-08** (panel in use, takeover/return control verified live, ADR 0006 fix re-verified mid-conversation).

Increments:
1. ☑ LLMProvider (Haiku, structured output via `messages.parse`) + institutional system prompt + Langfuse tracing with phone-number masking. Live-verified 2026-08-08: 3 real Haiku calls, traces audited in Langfuse via `langfuse-cli` (model, tokens, cost, session_id, tenant tag, masked phone all present).
2. ☑ KnowledgeProvider (Google Sheets via `google-auth` self-signed JWT + httpx) + in-memory TTL cache (expired cache + Sheets down → `KnowledgeUnavailable`, stale data never served); tolerant Spanish header aliases matched against the real sheet's headers (typo included); normalized insurer/study lookup. Live-verified 2026-08-08 against the real coverage sheet (87 insurers; sheet already carries a partial `Código LabWin` column → assumption #4 note). Studies: local mock CSV `data/studies_mock.csv` in the final format (`STUDIES_SHEET_ID` switches to Sheets, no code change). `tenants.json`: 3 sedes with clearly-marked test data pending real info.
3. ☑ FSM wired into `InboundService` (two-transaction flow, ADR 0005): CONSULTA_GENERAL loop, verbatim coverage quoting, DERIVADO_HUMANO on any failure or `pedir_humano` intent, silence in human states, takeover race closed by Tx2 re-check, image/audio/sticker fixed replies. `handoff.py` (derive/take/return) ready for the admin increment. 19 integration tests green. Deployed to staging 2026-08-08; live-tested by Mariano.
   - **Bug found and fixed same day (ADR 0006):** a real "¿Atienden PAMI?" mid-conversation derived to a human instead of answering. Root cause: replaying prior assistant turns as plain prose while this turn's output was grammar-constrained to JSON made the model loop on whitespace until `max_tokens` (~5% of calls — reproduced 19/20 failing before, 20/20 passing after, against the exact failing conversation). Fixed by replaying assistant history in the same JSON shape the grammar demands, plus an explicit LLM call timeout (25s) and one retry on unparsable output. The safety net itself worked correctly throughout — no patient was left without a reply. **Fix re-verified live by Mariano on 2026-08-08.** Staging test conversations were reset by hand against the database back then; that is now the `/reset` command (ADR 0016).
4. ☑ `/admin/*` endpoints (static bearer token, later cookie login) + operator panel — closed 2026-08-08, client replaced 2026-09-17 (ADR 0027). Backend endpoints (`app/admin/router.py`) added `messages.source` (agent|human, ADR 0007). The SPA at `/admin-ui/` is the operator client: conversation list with state filter/search, live history, take/return control, write-as-human, 5s/3s polling, browser notifications, light/dark. Production `ADMIN_API_TOKEN` still unset (production is a shell).
4b. ☑ Security hardening + tolerant coverage (ADR 0008) — closed 2026-08-08. **Prompt-injection:** deterministic pre-LLM detection in `app/services/security.py` (instruction-override / data-exfiltration / output-coercion patterns, accent-insensitive); a hit answers a fixed cordial refusal and never calls the LLM and never escalates (the model cannot reach patient data — AGENTS.md principle 1; the risk is reputational). System prompt hardened with a security block. **Tolerant coverage:** `get_coverage` falls back to an unambiguous prefix match, so "PAMI" resolves to the sheet's curated "PAMI UGL X - XXXVII" row and its verbatim conditions get attached again (the sheet stays untouched — the lookup was the bug, not the data). Ambiguous prefixes return None. 106 tests green; deployed to staging; live-verified against the real sheet (PAMI → conditions; injection phrase → detected; "Atienden por PAMI?" → not blocked).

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

## ☑ Operator panel redesign (cross-cutting, started 2026-08-10, closed 2026-09-17)

Rebuild of the F1 operator panel against a Claude Design mock: a dense
three-pane console — queue prioritised by waiting time, thread with distinct identity
per sender (patient / agent / operator), and a dossier showing the extracted order.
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
2. ☑ In-house SPA (ADR 0027) — **cutover 2026-09-17**. Operators per tenant
   **2026-09-17 (ADR 0028):** login is the `operators` table (N per lab,
   username unique globally, scrypt); cookie scoped to `tenant_id`; env
   `ADMIN_UI_*` only seeds LAB DEMO; bearer `ADMIN_API_TOKEN` remains a
   superuser. Vite + React + TypeScript + Tailwind in `admin-ui/`, served
   same-origin at `/admin-ui/` by the existing FastAPI process. Three panes:
   queue sorted by `state_changed_at` with `DERIVADO_HUMANO` ≠ `labwin_failed`;
   thread with three identities and signed media JSON; dossier paints
   extraction, omits gates when `validated_data` is null, shows
   `labwin_backend` / `labwin_write_status`. Composer (textarea + Enviar)
   is disabled until `CONTROLADO_POR_HUMANO`; `POST .../messages` still
   accepts a human message without takeover (scripts/Bearer). Agent
   workflow on this tree: Modern Web Guidance (Baseline 2024) before
   UI/CSS/JS; React Doctor after React edits (`npm run doctor` in
   `admin-ui/`).

**Deliberately not built (amended ADR 0023):** patient history still has no
table. Gate findings now persist to `orders.validated_data` and the dossier
returns them, plus `labwin_backend` / `labwin_write_status`. The SPA paints
them when `validated_data` is present (omit when null).

## ◐ Deploy pipeline (cross-cutting, started 2026-08-12 — ADR 0015)

Replaces hand-run `railway up` uploads, which recorded no commit: the deployment
history showed `-` for every row, so what staging ran was unanswerable and a rollback
meant rebuilding a tree by hand.

1. ☑ Reconciled `main` with `origin/main` (they had diverged: the F3 work sat on the
   remote while two panel commits sat locally, and staging ran the remote — the
   operator panel expected the JSON media response the local commit introduced). The
   operator-panel ADR was renumbered 0011 → **0014**, since F3 had already published its
   own 0011–0013.
2. ☑ `railway.json` (builder, migrate-then-seed pre-deploy, start command,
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

## ☑ Dev tooling: `/reset` command (cross-cutting, 2026-08-12 — ADR 0016; verified live 2026-08-22)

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

**Verified live against staging 2026-08-22** — four resets, no errors, no
`inbound.invalid_transition`, no derivations. Confirmed at the database, not from the
confirmation reply, which ADR 0016 warns proves nothing (it only needs `wa_phone`, which
reads fine off a detached object):

- **Purge lands.** After a reset following a real photo: `state=INICIO`, `context={}`,
  `sede_id=NULL`, `messages=1` (the confirmation alone), `orders=0`, `labwin_writes=0`.
  The order row created by `extraction.done` went with the messages, which is the
  invariant decision #4 exists for — both UNIQUE keys over `wa_message_id` emptied together.
- **`_replay_history` fix works.** The first message after a reset drew a normal answer,
  twice. Without it the surviving outbound confirmation makes `messages[0]` an assistant
  turn, the Messages API 400s and the conversation derives. This was a latent *production*
  bug, reachable through `recent_history`'s 20-message window with no reset involved.
- **Interception short-circuits `_decide`.** `inbound.accepted` → `inbound.reset` with no
  `knowledge.refreshed` between them, against a normal turn where it fires.
- **Idempotent**, and **`state_changed_at` is re-stamped from `INICIO`** — two resets three
  seconds apart, the stored timestamp matching the second. That is the explicit consequence
  of `set_state` skipping no-op transitions to protect the operator wait clock.

**Closed with four cases deliberately unexercised (Mariano's call, 2026-08-22).** Recorded
because a later failure here will look inexplicable otherwise: a reset from
`DERIVADO_HUMANO` (every verified reset left a conversational state — no `inbound.silenced`
appears anywhere in the window — so the branch that motivates the whole design, the
interceptor sitting ahead of the `HUMAN_STATES` return, never ran); the exact-match
negatives (`resetear`, `por favor /reset`); re-sending a photo after a reset; and the
flag-off path (`environment == "production"` → the text falls through to the normal
pipeline). The last one is the only assertion in the feature that protects a patient rather
than a tester, and it becomes reachable only when production is wired as F3 prep.

**No tests.** The suite was deleted on 2026-08-22 (see the audit section); this feature was
never covered by it in the first place.

## ☐ F3 — Autonomous order creation

Full flow: extraction → **gates** (report-only `gates.py` against `Nomen`/`ObraSoc`) → ask patient for missing data → sede choice → **summary + patient confirmation** → `POST /Pacientes` (via outbox, audited in `labwin_writes`) → confirmation with protocol number. POST failure handling: no blind retry (verify existence before retrying); any unrecoverable failure → `DERIVADO_HUMANO` with a message to the patient. First against `mock_labwin` and in `DRY_RUN` against prod; the switch to real writes is flipped manually by Mariano.

**Carried over from F2 (Mariano's call 2026-08-10):** gates in report-only mode and the one-off coverage ↔ `ObraSoc` cross-reference script (assumption #4; the sheet already carries a partial `Código LabWin` column).

**Exit criteria:** end-to-end order against the mock with full audit; zero writes without patient confirmation; zero duplicates under simulated webhook and outbox retries.

⚠️ The "tests written but not run yet" below is now history: **the suite was deleted on Mariano's call (2026-08-22)**, tests deferred to the end of the project. The three increments carry zero automated verification — see the end of the audit section for what that leaves unguarded and how to restore the suite.

Increments:
1. ◐ Durable extraction pipeline (ADR 0011): `order_extract` outbox item enqueued atomically with the ack; the worker runs the pipeline outside the claim transaction and applies the outcome (order row + FSM + reply) atomically; `orders.wa_message_id` UNIQUE (create-or-reuse) makes retries idempotent. Closes the F2 ack-without-outcome gap. **Tests written but not run yet** (Mariano's rule) — `test_order_flow.py` rewritten around the durable outbox (`worker.run_once()` drains the outcome), `test_extraction_service.py` now DB-free phase-A unit tests, `test_repositories.py` gains `create_or_reuse` idempotency.
2. ◐ Gates + validated_data (ADR 0012): `LabWinProvider.fetch_table` (path form); pure `services/gates.py` maps practices→`Nomen`, insurer→`ObraSoc` (via the sheet's `labwin_code`), doctor→`NumMedico`; critical findings (unknown practice, missing/unmapped `labwin_code`, photo orders not accepted) → `DERIVADO_HUMANO`; unavailable tables block — **and an empty table now counts as unavailable, not as "everything is invalid"** (ADR 0018). Where no write can happen (`DRY_RUN=true`) the gates are **report-only**: findings are persisted but do not derive, which is what the F2 carry-over asked for and what makes the flow runnable before LabWin is reachable. Output persisted in `orders.validated_data`. **Also fixes a latent F2 bug**: settlement facts (`order_coverage`, `order_document_number`) now persist to `conversations.context` across flow steps. **Tests written but not run yet** — `test_gates.py` (pure), flow gate tests with a fake reader.
3. ◐ Durable order write (ADR 0013): minimal patient confirmation (`ORDER_CONFIRM_ASK`, state `CONFIRMANDO_ALTA` — `CONFIRMACION_PACIENTE` at the time, split by ADR 0019) → durable `labwin_create_order` outbox item → `services/intake.py` builds the `POST /Pacientes` payload → **create on the first attempt, verify-then-create only on a retry** (ADR 0018 corrects F3.3, which verified on every attempt and therefore reused any protocol the patient already had from that day instead of creating the new order) → outcome atomically audits `labwin_writes` + sets `orders.labwin_numero`/status → `CONFIRMADA` with protocol number. `DRY_RUN` logs the write and closes without claiming a registration. **Tests written but not run yet** — write flow tests (confirm/decline/unclear/failure/retryable-retry/dry-run), `test_intake.py` (pure), provider POST + verify tests, `get_sede` repository test.

## ◐ Audit of the deterministic tree (2026-08-12)

A critical read of the LLM layer and the routing tree, verified by execution (every
`(state → target)` the router can emit evaluated against `can_transition`; the FSM table
compared against F2 with `git show`) plus five conversations simulated against the real code.
It found **14 bugs and 9 design gaps**. Two batches are applied; the rest is below.

**The headline:** the router and `VALID_TRANSITIONS` had been disagreeing silently **since
F2**. Seven of the routes the router emits targeted states the table declared unreachable —
including the main happy path (photo → matching insurer → ask sede) — and `_apply_decision`
skipped the transition **while sending the reply anyway**. The conversation stayed in
`EXTRAYENDO`, and the patient's answer derived to a human. `tests/test_order_flow.py:305`
asserts a state the code could not produce, so the suite has been red since F2; CI runs ruff
only, so nothing caught it.

☑ **Batch 1 — stop breaking silently** (ADR 0017): fail-closed transitions (an undeclared edge
derives, and neither the reply nor the decision's outbox items go out); the seven missing edges
added; `ROUTER_ROUTES` + `assert_router_edges_are_declared()` as a **boot gate** (verified in
both directions — against the pre-fix table it reports exactly those seven); `_extract_dni` now
requires **contiguous** digits (`"¿puedo ir el 12/03 a las 7:30?"` used to parse as DNI
`1203730`, which became the patient's `HClin`); text arriving in `EXTRAYENDO` gets an ack
instead of a derivation.

☑ **Batch 2 — let F3 face real traffic** (ADR 0018): three bugs that all read *"unknown"* as
*"no"* — a missing spreadsheet column blocking every order, an empty LabWin table counting as
"everything is invalid", and verify-then-create running on the first attempt. Plus gates
report-only under `DRY_RUN`, and a closing message that no longer claims a registration that
never happened (now in WhatsApp's `*bold*`, not Markdown's).

☐ **Not done yet — bugs**, roughly by blast radius:

- **B7** `handle` reads `conversations.state` *before* taking the advisory lock and never
  refreshes (`repositories/conversations.py` `get_or_create` → `acquire_lock`), so with two
  near-simultaneous messages the second decides on a stale state and context. Tx2 validates the
  *transition*, not the *branch chosen*. Fix: lock, then re-`get`/`refresh`.
- **B9** the slow-item claim is not durable (see the queueing section of `architecture.md`).
  Harmless at one worker, double replies at two. Prerequisite for scaling out.
- **B11** `_patient_status` spends a LabWin round trip per DNI to populate
  `context["order_patient_status"]`, which **nothing reads**. Superseded by T1 rather than
  deleted: the call is right, discarding its `RecordSet` is not. (`OrderStatus.VALIDATED` is
  likewise never assigned.)
- **B12** the prompt-injection refusal runs before state routing, so it also fires on answers to
  closed questions and silently eats the turn. Scope it to the conversational states.
- **B13** `return_control` drops to `CONSULTA_GENERAL` leaving `pending_question`,
  `order_sede_id` and `order_document_number` set, so a later flow skips steps. (Its docstring
  claims it resumes where the operator left off; it never did.)
- **B14** image captions are discarded in `parse_webhook`; `/reset` races an in-flight slow item.

☐ **Not done yet — design gaps and the tooling they need.** Four decisions taken with Mariano
on 2026-08-12, from the simulated conversations:

- **D1 — LabWin is the patient's memory**; we build none of our own. The `Pacientes` read by
  `TipoDoc`+`HClin` already returns `Nombre`, `Apellido`, `Sexo`, `FNacim`, `Mutual`, `Carnet`,
  `Telefono` (`labwin-api.md`), and `find_patient` throws all of it away to return a bool.
  ⚠️ The same row carries `Resultados`: the read **must** project with `Fields`, or clinical
  values enter the process, the logs and Langfuse.
- **D2 — identity is verified, not assumed.** Today `HClin` (typed by whoever is writing) and
  `Nombre` (read off the photo) can belong to two different people and nothing compares them —
  a mother sending her child's order contaminates the laboratory's master record. On mismatch,
  ask whose order it is (assumption #7).
- **D3 — whoever takes control finishes it.** The agent does not retry after a derivation. Needs
  a "finalise" action, distinct from `return-control`, that closes the case and removes it from
  the queue — today `orders.status` stays `extracted` forever and `labwin_failed` keeps flagging
  the row, so the operator queue has no exit.
- **D4 — mid-flow, the LLM classifies and the code routes.** The collection states treat any text
  that is not the expected answer as a patient error: two reasonable questions ("¿voy en
  ayunas?") and the flow derives without answering either.

  | # | Tooling | From |
  |---|---|---|
  | T1 | LabWin patient read (`find_patient` → a row, `Fields`-projected) | D1 |
  | T2 | Identity gate: compare LabWin's `Nombre` with the order's; ask on mismatch | D2 |
  | T3 | Deviation classifier + re-ask without consuming an attempt | D4 |
  | ~~T4~~ | ☑ **Done 2026-08-22** (ADR 0022): preparation is stated in the closing, all-or-nothing, fasting resolved as a number so the strictest study in the order wins. `data/studies_mock.csv` still needs a biochemist's sign-off | H7 |
  | T5 | Full dossier in the panel: gate findings, coverage, sede, and a **persisted** derivation reason (today `derive_to_human(reason=…)` only logs) | H5 |
  | T6 | "Finalise" action for the operator | D3 |
  | T7 | Watchdog over `state_changed_at` for conversations stranded in non-terminal states — nothing today notices a flow that quietly stopped | H1 |
  | T8 | Write `conversations.sede_id` (the column exists; the flow only ever sets `context["order_sede_id"]`, so the panel's sede column is always empty) | H5 |
  | T9 | Clear the per-order scratchpad (`pending_*`, `*_attempts`) when an order closes | H2 |
  | T10 | Cover `CONFIRMADA` in `detect_order_intent` — the returning patient currently falls through to the LLM | H8 |

☒ **The first step, and the cheapest — no longer available.** This block used to say: run the
existing suite, it has never been green since F2, F3's tests have never been executed at all, and
everything above is worth less than that one run. **The suite was deleted on Mariano's call
(2026-08-22)** — tests are deferred to the end of the project.

That removes the mechanism, not the debt. Five bodies of work now carry **zero automated
verification**: F3 increments 1, 2 and 3 (durable pipeline, gates, durable write), batch 1
(ADR 0017) and batch 2 (ADR 0018) of this audit. Nothing checks the DNI contiguity fix, the three
"unknown as no" fixes, verify-then-create ordering, or gates-report-only-under-`DRY_RUN`; the only
runtime guard that survives is ADR 0017's boot gate, and it covers router↔FSM divergence and
nothing else. Everything below the bug list stays unverified until tests return, and the bugs
listed above were found by reading and by simulation, which is now the only tool left.

Restoring the suite: `git checkout 67a454e -- tests/` (the commit before the deletion).
`tests/conftest.py` held the only copy of the test-DB bootstrap — it recreates `labo_agent_test`
on the staging instance and applies the real Alembic migrations (ADR 0002) — and
`tests/fixtures/sample_order.png` is a real order photo. `pytest`/`pytest-asyncio` stay in
`pyproject.toml`. It was red when deleted; expect failures on the first run.

**On LangGraph/LangChain:** the decision was reopened during the audit and **stands**. The
strongest argument for a framework is exactly the bug found here — a declarative table drifting
from a hand-written router, which a graph cannot express. But the durability primitives
(advisory lock, `FOR UPDATE SKIP LOCKED`, ADR 0005's two-transaction split, `wa_message_id`
idempotency) are ours and correct; a checkpointer models one *execution*, not a message arriving
days later; and it would want to own the state `/admin/*` and the operator panel read. The boot
gate buys the one property the framework offered. Reasoning in full in ADR 0017.

## ◐ Flow map + flow corrections (2026-08-22/23)

Started because Mariano had lost track of what the agent does. Building the map
is what surfaced everything below — none of it came from reading the code with
an intent to audit.

☑ **The map** — we built a generated HTML map from `VALID_TRANSITIONS`,
`ROUTER_ROUTES` and an AST pass over every `_Decision(...)` in `inbound.py`.
Generated, never drawn: the project already paid for a hand-maintained table
drifting from the router (ADR 0017). Published as an Artifact. That HTML
tooling was later removed (2026-09-17); the ADR 0017 boot gate remains.
Presentable Archify drawings of the current staging runtime and FSM (read from
code, not from that tooling) live in `docs/archify/`. They illustrate; the
table and the router still govern.

☑ **ADR 0019** — `CONFIRMACION_PACIENTE` split into `ELIGIENDO_SEDE` and
`CONFIRMANDO_ALTA`. Pure refactor (47 leaves and 24 derivations before and
after). Migration `9a1c4e77b820`. `pending_question` now has 17 writers and
zero readers.

☑ **ADR 0020** — the map showed 24 of 47 leaves deriving, about 14 of them the
flow giving up on a reasonable patient. Per-step retry budgets, a matcher for
the coverage shortlist, "no" leading to `CORRIGIENDO_DATOS`, a mid-step
deviation classifier, and `fuera_de_alcance` as a distinct outcome in both the
general chat and mid-flow.

☑ **ADR 0021** — `mock_labwin` deployed as staging's LabWin over the private
network; staging moved to `DRY_RUN=false`. Also fixed: **every LabWin read had
never worked** (`client.get(json=...)` is a TypeError in httpx), and
`_match_nomen` discarded exact matches that overlapped other rows.

☑ **ADR 0022** — preparation in the closing; fasting as a number.

☑ **ADR 0024** — a photo is a read when it has practices. Identity missing
or illegible is asked later, not by a reshoot. Zero practices or
`is_medical_order=false` still spend the two-photo budget, then human.
Pipeline exceptions still derive immediately.

☑ **ADR 0025** — confirmation lists the practices that were read. Same
yes/no, same `CONFIRMANDO_ALTA`. Name, stamp and diagnosis stay off the
message. A dubious line is counted (`unread_practice_count`), not guessed,
and the patient is told it is confirmed at the mostrador.

☑ **ADR 0026** — staging 2026-08-30: order-photo vision 400'd because
Pydantic's `ge=0` became `"minimum": 0` on the Anthropic schema.
`_output_format` sanitizes unsupported keywords (and folds them into
`description`); parse-time validation stays on the model.

☑ **The universal net had a hole.** `_decide`'s docstring promised it never
raises; it did, and the exception escaped through the BackgroundTask so the
patient got **silence** — the one outcome AGENTS.md principle 3 rules out. `handle()`
now catches anything from `_decide` and derives.

☑ **Tone** — every patient-facing literal moved to a professional register, and
both prompts carry the same rules so generated replies do not drift back.

☑ **Identity** — conversational prompts no longer open as "asistente virtual".
The speaker is the lab admin on WhatsApp; greetings get a matching saludo
and an offer to help, no self-introduction.

☑ **Etapa 1 (2026-08-30, ADR 0023) — happy path structurally completable
against `mock_labwin`.** Code and mock data only; this environment cannot
reach Meta or Railway's private network.

What was actually wrong, verified from the live coverage sheet and the
code (the "F3.2 never produced `validated_data`" and "mock missing
BRISTOL's code" hypotheses, checked):

- `Código LabWin` is **empty on every row** of the coverage sheet,
  including BRISTOL and OSDE. The filled column is `Código Mutual` (OSDE
  = 69; BRISTOL = empty). The provider only read `Código LabWin`, so
  every insurer arrived at the gate with `labwin_code=""` — on staging
  that is a critical finding and the conversation derives. Fallback:
  prefer `Código LabWin`, else `Código Mutual` (ADR 0023).
- BRISTOL has **neither** code. The mock's `ObraSoc` 77 is a placeholder;
  the gate looks up the sheet's code, not the name, so 77 cannot unblock
  it. The finding now says both cells are empty. The leftover is filling
  the sheet, then setting that number on the mock.
- OSDE can complete today: sheet 69 is now an `ObraSoc` row. New mock
  protocols are numbered from 990001. The dossier exposes
  `labwin_backend=mock`, `labwin_write_status` and `validated_data`.
  Patient-facing copy does not mention the mock.
- **2026-09-17 — mock ObraSoc seeded from sheet Mutual codes.**
  `mock_labwin/data.json` ObraSoc has a row for every coverage-sheet
  `Código Mutual` that does not collide with an existing `Numero` (84
  added; 13 seed rows kept). Staging gates can match OSDE 69, ASE MEDIFE
  11, PAMI UGL 2729, etc. BRISTOL stays 77 and OSMEBA is 78 (sheet cells
  still empty — filling `Código LabWin` is a sheet edit). IOMA Mutual=1
  is not added: `Numero` 1 remains PARTICULAR; IOMA stays 23. Production
  / `DRY_RUN` untouched.

☐ **Leftover — live on staging only (cannot be done from this VM):**
- api → `mock-labwin.railway.internal` health 200 (`"service":
  "mock-labwin"`). No public URL, by ADR 0021. No endpoint triggers a
  LabWin read without a conversation, so the first real order is still
  the reachability proof.
- One WhatsApp photo through the full flow: nonempty
  `orders.validated_data`, `labwin_numero` in 990001+,
  `labwin_writes.status=success` (not `dry_run`), dossier
  `labwin_backend=mock`. An OSDE photo can close this; a Bristol photo
  will derive on coverage until the sheet cell is filled.

☐ **Raised in priority by this work:** T6/D3 and T7. `DERIVADO_HUMANO` is a
one-way door — an off-topic question used to land a patient there and every
later message was silenced. The routing is fixed; the door is not.

☐ **Known and not addressed:** `Nomen` matching has no synonym layer (the mock
was tuned to one real order to get past it); B12 still refuses injections ahead
of state routing; a patient asking about fasting *after* the closing still gets
deflected, since the requirements are not in the conversational prompt.

## ◐ Mostrador redesign (cross-cutting, started 2026-09-19)

**Docs note (2026-09-20):** F3 increments and `docs/phases/` entries above are historical context; the six-phase mostrador redesign (ADR 0029–0035) is a cross-cutting cut, not a new F-phase close. Archify maps in `docs/archify/` were regenerated to match staging (`5a7fa8d`).

Approved plan (`propuesta-mostrador-final.md`, Mariano 2026-09-19): the turn/pedido
split, the "papel" as its own table, and Jev moving from shadow to guard or primary
classifier depending on the numbers. Increments 0 and 0.5 can run before the rest;
1.5 (replay) is not negotiable before 2 — see the plan for the full increment list.

1. ☑ **Increment 0** (ADR 0029) — `detect_order_negation` vetoes the photo invite
   ("no tengo orden" no longer matches "tengo orden" as a substring); the
   general-chat prompt stops assuming "quiere estudios" implies "tiene orden" and
   asks instead, closing with the handoff tone (no scratchpad capture yet); Jev
   (TypeSafe) classifies every inbound text turn in the background against a
   closed catalog and logs `jev.shadow` next to what the code path did — zero
   effect on the reply or the FSM. No new dependency (direct HTTP, not
   `typesafe-sdk`); never `langchain_typesafe`.
2. ☐ Increment 0.5 — out-of-hours message after a derive; the mostrador answers
   again if nobody has taken the thread in a few hours.
3. ☑ **Increment 1, structured reading** (ADR 0030) — every patient text turn is
   read once into a `TurnProposal` (`intent` + `TurnEntities` + `proposed_action`)
   by one Haiku structured-output call (`interpret_turn`, prompt in
   `app/prompts/turn.py`), logged as `turn.proposal` with digit runs masked. The
   router still routes as before with one exception, the sin-orden turn, whose
   two sources are kept apart on purpose: an explicit `detect_order_negation`
   match derives from the router with a fixed handoff, while the interpreter's
   `has_order is False` alone only vetoes the photo invite and passes a hint to
   the `consulta_general` prompt, which asks or derives as it already does — a
   misread costs one question, not an unrecoverable handoff. Skipped for
   in-flight states and injections. Fails closed to the pre-ADR-0030 path.
   `jev.shadow` gained `turn_intent` + `agrees`.
   **Capture, the other half of this increment** (ADR 0032) — pure validators
   (`app/services/validators.py`: a DNI is 7–8 digits and not the number next
   to "tel"/"credencial"/"hs", a sede mention resolves to one of the tenant's
   or to `AMBIGUOUS`, an insurer mention to one coverage row, practices to
   `Nomen` through the gates' own matcher) feed a versioned draft in
   `conversations.context["scratchpad"]`: sede, dni, insurer, has_order,
   particular, practices, each with `{value, source, at}` where source is
   `stated` | `inferred` | `from_order`. Written on every text turn, read by
   `_advance_flow` / `_route_extraction` before they ask for coverage, sede or
   DNI — `stated` fills the slot and skips the question, `inferred` fills it
   and asks a yes/no in the same state that used to ask openly, `no` forgets
   it. Precedence: typed DNI beats OCR, chat beats the paper on coverage and
   particular, the order beats chat on practices, the last explicit correction
   wins on sede. No new states, no new router edges, `/reset` clears it. Two
   bugs fixed on the way: a chat-typed DNI was never persisted to
   `order_document_number` (found by the increment 1.5 replay), and the
   confirmation reached on the photo's own turn listed no practices.
   **Still pending:** none of the capture half — the sin-orden *write* landed
   in increment 2 / Phase 5 (ADR 0034).
4. ☑ **Increment 1.5** (ADR 0031) — `scripts/replay/` (entry point
   `python -m scripts.replay`) reconstructs conversations turn by turn from
   `messages`/`conversations`/`orders` (a **read-only** `REPLAY_DATABASE_URL`,
   never the app's own `DATABASE_URL`) or from three authored fixtures plus
   the real "no tengo orden, es para un adn" thread
   (`scripts/replay/fixtures/`, phone numbers redacted), and runs each turn
   through today's `_decide` — including increment 1's `interpret_turn` —
   with every side effect stubbed — LabWin, WhatsApp, S3 and the
   Jev/TypeSafe shadow call (ADR 0029) always; Anthropic (both `converse` and
   `interpret_turn`) behind `--llm live|cached|off`, default off using a
   cached `turn.proposal`-shaped entry when one is given or a neutral stub
   otherwise. Prints
   `old_reply | new_reply | old_state→new_state | context delta` to
   Markdown/CSV plus a same/different/new-derives/lost-derives/re-asked-slots
   summary. A `Brain` protocol (`scripts/replay/models.py`) is the seam
   increment 2's `decide()`/`requests`-table policy swaps in without touching
   the loaders, the FSM simulation or the report writers. Found a real,
   previously-undocumented gap while being built: the chat-typed DNI answer
   is never written to `context["order_document_number"]` (only the
   photo-extracted one is), so a sede-only correction still re-asks the DNI.
   No dependency added; no `app/` change. Gates are skipped, not simulated
   (no LabWin read) — a real, accepted limitation, not a bug. This VM cannot
   reach staging; DB mode is exercised against local Postgres with a
   hand-seeded conversation. No automated tests (project rule) — see the
   ADR's "Testing" notes for what was verified manually.
5. ☑ Increment 2 — **Phase 4 (ADR 0033) + Phase 5 (ADR 0034):** `decide()` +
   `DialogueAct` + `render()`, then the `requests` table, seven wizard states
   collapsed, `ALLOWED_ACTS` + `assert_acts_declared()` boot gate, and
   sin-orden write (including particular; doctor skipped for that kind only).
   Replay `--fixture --llm off`: photo happy path no lost derives; fixture 2
   (ADN, no order, particular) enqueues `labwin_create_order` after
   confirmation; “Wilde o Quilmes” stays needed.
6. ☑ Increment 3 / **Phase 6** (ADR 0035) — `return_control` resumes the open
   request (`COLLECTING` / `READY` / `EXTRACTING` / `WRITING`); `DONE` if the
   alta already landed; `INICIO` if the paper is missing, `NONE`, or `HUMAN`.
   Next patient turn re-issues `AskSlot` / `ConfirmList` / `Waiting`; no
   auto-resume from `DERIVADO_HUMANO` without an operator. Jev stays in
   shadow: `scripts/jev_agreement.py` + `docs/jev-shadow-report.md` (live
   percentages pending staging logs). Promotion to guard is a later ticket.

## ☐ F4 — Invoice & payment link (design only, implementation deferred)

Extension points ready: reserved FSM states (`ESPERANDO_PAGO`, `PAGO_CONFIRMADO`), `orders.payment_status` / `orders.invoice_ref`, generic WhatsApp document sending in the provider. **Do not implement Mercado Pago or invoicing.**

**Exit criteria:** adding payments later requires no schema migration and no changes to the existing FSM — only filling the extension points.

## ☐ F5 — Results over WhatsApp

Results via `/novedades` and/or document lookup; identity validation (document + partial phone match, criterion to close with the client); PDF delivery (`PDFBase64`) only for `Completo` protocols; fan-out across sedes depending on the pending answer in `docs/assumptions.md` #1.

**Exit criteria:** a patient with complete results receives them; a patient without results or with doubtful identity gets a clear message or a handoff.
