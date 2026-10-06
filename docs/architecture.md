# Architecture

## Layout

```
labo-agent/
├── app/
│   ├── main.py                  # FastAPI app: webhook → IngestService; builds the desk engine + worker
│   ├── config.py                # Pydantic Settings: env, DRY_RUN, model, tenants/sedes
│   ├── db.py                    # Async engine + session factory
│   ├── models.py                # SQLAlchemy ORM models (schema per docs/database.md)
│   ├── observability.py         # structlog JSON + Sentry + Langfuse (masking) + digit masking
│   ├── domain/                  # Pure models, no I/O
│   │   ├── conversation.py      # Conversation states, valid transitions, state_for_form
│   │   ├── form.py              # IntakeForm: the one store of request facts, missing(), fingerprint
│   │   ├── order.py             # OrderExtraction (raw vision output), OrderStatus
│   │   └── tenant.py            # Tenant, Sede
│   ├── prompts/                 # desk.py (system prompt + state block), extraction.py (vision)
│   ├── providers/               # One class per external service. All external I/O lives here.
│   │   ├── llm.py               # desk_turn (one tool-loop step) + extract_order (vision)
│   │   ├── whatsapp.py          # Cloud API: send text, react, download media
│   │   ├── labwin.py            # REST client per sede: tables, find, create order
│   │   ├── storage.py           # S3-compatible media bucket
│   │   └── knowledge.py         # Coverage spreadsheet reader/parser for imports (coverage itself is in Postgres)
│   ├── services/
│   │   ├── ingest.py            # Webhook: store message + schedule the conversation's turn (one tx)
│   │   ├── desk/                # The tools engine (ADR 0061)
│   │   │   ├── engine.py        # Turn job, photo outcome, LabWin write outcome, give_up
│   │   │   ├── tools.py         # The model's tools; every value validated by code
│   │   │   ├── choices.py       # Tap options (buttons/lists) built by code (ADR 0078)
│   │   │   └── templates.py     # Messages with consequences (ack, summary, closing, handoff)
│   │   ├── labwin_tables.py     # Per-tenant cache of Nomen / ObraSoc / Medicos
│   │   ├── tenant_knowledge.py  # Per-tenant KnowledgeSource: coverage from Postgres (ADR 0067)
│   │   ├── coverage_admin.py    # Coverage edits: lock + base revision, findings (ADR 0067)
│   │   ├── coverage_import.py   # Coverage import (xlsx/csv/sheet → replace|merge) and xlsx export
│   │   ├── practice_catalog.py  # LabWin nomenclator export → catalog rows, days, diff (ADR 0071)
│   │   ├── practice_resolution.py # Operator picks a handed-off line's practice; the bot resumes (ADR 0073)
│   │   ├── practice_schedule.py # Days a study is done × sede hours; results turnaround (ADR 0074)
│   │   ├── validators.py        # DNI, sede, insurer, practices → facts or nothing
│   │   ├── coverage.py          # Insurer match: exact, prefix, name + plan (ADR 0049/0063)
│   │   ├── coverage_practice.py # Sheet verdict for one practice
│   │   ├── gates.py             # Pre-write gates against LabWin tables
│   │   ├── intake.py            # Validated order → POST /Pacientes payload
│   │   ├── extraction.py        # Photo: download → bucket → vision
│   │   ├── opening_hours.py     # Inherited copy, never regenerated
│   │   ├── handoff.py           # DERIVADO_HUMANO / take / return control
│   │   └── reset.py             # /reset wipe (non-prod)
│   ├── repositories/            # Postgres access, one class per aggregate (conversations, messages, requests, orders, outbox, coverage, practices, practice_aliases, …)
│   ├── workers/outbox.py        # Leased, concurrent consumer; per-conversation order
│   └── admin/                   # /admin/* API + SPA static mount (ADR 0027/0028)
│       ├── router.py            # Queue, thread, dossier, take/return, Finalizar, send
│       ├── config.py            # /admin/config: coverage list, import, history, «Probar» (ADR 0067)
│       ├── practices.py         # /admin/config practices: catalog, import, remembered names (ADR 0071/0079)
│       ├── practice_choice.py   # Operator picks or removes a pending line's practices (ADR 0073)
│       ├── session.py, passwords.py  # Operator cookie session, scrypt hashes (ADR 0028)
│       └── spa.py               # Serves the built SPA at /admin-ui/
├── admin-ui/                    # Operator console (Vite/React). Built into app/admin/static.
├── mock_labwin/                 # FastAPI server mimicking the Biodata API (invented data)
├── migrations/                  # Alembic
├── scripts/golden/              # Outcome-graded golden conversations (python -m scripts.golden)
└── docs/
```

Layering rule: `domain` imports nothing from the app; `providers` talk to one external system each; `services` orchestrate and own transactions. The model talks only through the desk tools; it never calls LabWin, and a write only happens through the code-gated confirmation.

## One patient turn (ADR 0061)

1. **Ingest.** The webhook stores the message (dedupe on `wa_message_id`) and upserts the conversation's pending `conversation_turn`, in one transaction. A burst pushes the turn's due time, so several messages become one turn.
2. **Turn job.** The worker leases it (never two turns of one conversation at once) and `DeskEngine.process_turn` loads the open form, the full history and the unhandled messages.
3. **Branches decided by code, no model:** `/reset`; a human owns the thread (silence); a photo or write in flight (text waits; a second photo is acknowledged); a new photo (ack template + `order_extract`); media that is not a photo.
4. **Model.** Otherwise one conversation with the desk model: stable cached system prompt, the whole conversation, and a state block (form + `missing()` + events) in the last user message. The model calls tools; each validates with code and changes only the in-memory form. At most `DESK_MAX_STEPS` steps.
5. **Reply.** A terminal tool (`complete_request`, `confirm_order`, `hand_off`) or a spent attempt budget makes the reply a template; otherwise it is the model's text, with inherited text (hours, study days, a coverage excerpt) appended verbatim by code — before the model's closing question, if it ends in one.
6. **Apply.** One transaction with an optimistic `conversations.version` check: form → `requests`, messages marked handled, reply → outbox, conversation state mirrored from the form, any extraction or LabWin write enqueued, masked transcript → `turn_debug`.
7. **Outcomes.** Vision stores only the `orders` row and schedules a turn; that turn puts the read on the form and checks its studies against Nomen (a study LabWin does not know, or one that fits several practices, hands off there — ADR 0070/0071). The LabWin write commits a `started` audit before the POST and closes (template with protocol) or hands off.
8. **Failures.** A transient model error retries the job with backoff; a dead-lettered turn, photo or write calls `give_up` (handoff notice, derive, form closed). The patient always gets a reply.

## Conversation states

`conversations.state` mirrors the open request's status (`state_for_form`): `INICIO` (no request), `COLLECTING`, `EXTRACTING`, `READY` (summary shown, waiting for yes), `WRITING`, `DONE`. Cross-cutting: `DERIVADO_HUMANO` and `CONTROLADO_POR_HUMANO` (an operator took over; the agent stays silent). `ESPERANDO_PAGO` / `PAGO_CONFIRMADO` are reserved for F4. `VALID_TRANSITIONS` in `app/domain/conversation.py` is checked on apply; an undeclared move derives (ADR 0017). `return_control` resumes the open request's status.

The request facts live in one place: the `IntakeForm` stored as the `requests` row. `conversations.context` is empty since ADR 0061.

**`DERIVADO_HUMANO` is a one-way door.** Everything the patient writes afterwards is silenced until an operator acts: take and return the thread, or **Finalizar** the case with an outcome (ADR 0065) — loaded by hand in LabWin (order → `loaded` with the protocol, conversation → `DONE`), resolved without an alta, or discarded (→ `INICIO`). Finalizar closes any open request, marks pending inbound handled, bumps `version` and sends the patient nothing. With nobody watching the panel the patient stays unanswered (roadmap T7).

## Knowledge bases

1. **Insurer coverage — Postgres, per tenant (ADR 0067).** `coverage_entries` is the list the bot answers from; every change is a `coverage_revisions` row with the full list afterwards (restorable). Columns: name, acronym, attention conditions (pre-formatted for WhatsApp — **quoted verbatim, never regenerated**), requires-authorization, order validity in days, accepts photo order, LabWin `ObraSoc` code. A spreadsheet (the client's sheet, an Excel/CSV upload) is only an **import**, parsed with the same tolerant headers as before. `KnowledgeDirectory.for_tenant(slug)` gives the desk a `KnowledgeSource`; coverage is cached per tenant, keyed on the latest revision id. An empty list raises `KnowledgeUnavailable` (the desk asks or derives; never «no trabajamos con…» from an empty read). A tenant with no list yet has no coverage (same as an empty one); its first list comes from the panel «Importar» or `python -m scripts.import_coverage <tenant>` (reads `COVERAGE_SHEET_ID`).
2. **Study preparation** (fasting, pre-analytic requirements): no source today. The mock CSV and the feature were removed on 2026-10-06 until the laboratory defines where it comes from (ADR 0077); a preparation question hands off to a person.

## Queueing & idempotency

- `outbox` table in Postgres; no Redis/broker. Outbox rows are written **in the same transaction** as the state change that originates them.
- **Inbound is durable (ADR 0061).** The webhook stores the message (dedupe: `messages.wa_message_id` UNIQUE) and upserts the conversation's pending `conversation_turn` in one transaction, then answers 200. A database failure answers 500 so Meta retries. Status callbacks with no messages still get 200. No `BackgroundTasks`.
- **Bursts are one turn.** One pending `conversation_turn` per conversation (partial unique index); each new message pushes its due time by `TURN_DEBOUNCE_SECONDS`, never past `TURN_MAX_WAIT_SECONDS` after the first. The turn consumes every inbound row with `handled_at IS NULL`.
- **Lease.** `claim_due` picks due rows with `FOR UPDATE SKIP LOCKED`, moves them to `processing` with `locked_until`, and commits. Items run concurrently (`OUTBOX_CONCURRENCY`) outside any transaction; the outcome (`done`, pending with backoff, or `failed`) commits in a fresh transaction. An expired lease makes the row claimable again, so N workers are safe.
- **Per-conversation order.** Sends and turns are claimed head-of-line per conversation and type: bubbles never race, and a conversation never runs two turns at once.
- Delivery is **at-least-once**: handlers must be safe to re-run. Turns only consume unhandled messages; extraction is keyed by `wa_message_id`; a LabWin retry verifies before creating.
- The consumer runs as an asyncio task inside the API process (ADR 0003); splitting it out is a deployment change.
- Every LabWin write audited in `labwin_writes`.
- `POST /Pacientes` creates on the first attempt and only **verifies before creating on a retry** (ADR 0018) — the verification window matches any protocol the patient already has from the same day, which on a first attempt silently swallows the new order.
- `DRY_RUN=true` (the default, and what production still runs): external writes (LabWin, later payments) are logged, not executed. It also puts the **pre-write gates in report-only mode** (ADR 0018): findings are still persisted to `orders.validated_data` but do not derive the conversation. The two are deliberately tied to one setting so gates block exactly when a real write can happen.

  **Staging runs `DRY_RUN=false`** since 2026-08-22 (ADR 0021): it writes for real against `mock_labwin`, which returns a genuine protocol number, and the gates block. Flipping this flag on staging therefore changes two behaviours at once, on purpose.
