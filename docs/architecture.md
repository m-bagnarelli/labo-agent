# Architecture

## Layout

```
labo-agent/
├── app/
│   ├── main.py                  # FastAPI app + WhatsApp webhook (verify + receive)
│   ├── config.py                # Pydantic Settings: env, feature flags, DRY_RUN, tenants/sedes
│   ├── db.py                    # Async engine + session factory (session_scope)
│   ├── models.py                # SQLAlchemy ORM models (schema per docs/database.md)
│   ├── observability.py         # structlog JSON + Sentry init (Langfuse in F1)
│   ├── domain/                  # Pure models, no I/O
│   │   ├── conversation.py      # FSM states and valid transitions
│   │   ├── order.py             # Medical order: raw extraction vs validated data
│   │   └── tenant.py            # Tenant, Sede
│   ├── providers/               # One class per external service. All external I/O lives here.
│   │   ├── llm.py               # LLMProvider: single gateway to the model (Haiku chat, Sonnet vision)
│   │   ├── whatsapp.py          # Cloud API: send text/media, mark read, download media
│   │   ├── labwin.py            # REST client per sede: get_table, find_patient, create_order
│   │   ├── storage.py           # S3-compatible media bucket (Railway; R2-migrable)
│   │   └── knowledge.py         # Coverage + studies via Google Drive/Sheets API, in-memory TTL cache
│   ├── services/                # Use cases. Orchestrate domain + providers + repositories.
│   │   ├── inbound.py           # Incoming message → dedupe → lock → FSM → reply
│   │   ├── extraction.py        # Order photo → structured data (vision) + image pre-processing
│   │   ├── coverage.py          # Insurer matching + conditions (deterministic exact/prefix/fuzzy)
│   │   ├── order_intent.py      # Deterministic detection of order announcements in text
│   │   ├── gates.py             # Pre-write gates (validation against Nomen/ObraSoc) — F3
│   │   ├── intake.py            # Patient confirmation → outbox → POST to LabWin — F3
│   │   ├── security.py          # Deterministic prompt-injection refusal, pre-LLM
│   │   ├── reset.py             # /reset dev command: wipe one conversation — non-prod only
│   │   └── handoff.py           # DERIVADO_HUMANO / CONTROLADO_POR_HUMANO / return
│   ├── repositories/            # Postgres access, one class per aggregate
│   ├── workers/                 # Outbox consumer (no retention purge exists yet)
│   └── admin/                   # /admin/* API + SPA static mount (ADR 0027).
                                 # Cookie login is operators per tenant (ADR 0028);
                                 # bearer ADMIN_API_TOKEN is a superuser.
├── admin-ui/                    # Operator console (Vite/React). Built into app/admin/static.
├── mock_labwin/                 # FastAPI server mimicking the Biodata API (invented data)
├── migrations/                  # Alembic
├── tests/                       # deleted 2026-08-22; restore from 67a454e
└── docs/
```

Layering rule: `domain` imports nothing from the app; `providers` talk to one external system each; `services` orchestrate and own transactions; the LLM never calls LabWin — the FSM and gates (deterministic code) decide every transition and write.

## Conversation FSM (minimum states)

```
INICIO → CONSULTA_GENERAL | ESPERANDO_ORDEN → EXTRAYENDO → VERIFICANDO_COBERTURA
       → ELIGIENDO_SEDE → PIDIENDO_DATOS → CONFIRMANDO_ALTA → CARGANDO_LABWIN → CONFIRMADA
```

One state, one question (ADR 0019). Note the order: **sede is asked before the DNI**, so `ELIGIENDO_SEDE` precedes `PIDIENDO_DATOS` despite what the names suggest. That is the one thing about the flow you cannot read off the state names.

That line is the happy path, not the whole graph. Three families of edge do not appear in it and are load-bearing: the extraction outcome can settle the coverage on its own and jump from `EXTRAYENDO` straight to `ELIGIENDO_SEDE`, `PIDIENDO_DATOS`, or even `CONFIRMANDO_ALTA` when a returning patient still has sede and DNI in context; a new photo restarts extraction from **every** state that can still receive one, `CONFIRMADA` included; and declining the confirmation goes to `CORRIGIENDO_DATOS` and back into the chain (ADR 0020).

Cross-cutting states reachable from anywhere: `DERIVADO_HUMANO` (universal safety net), `CONTROLADO_POR_HUMANO` (operator took over; the LLM stays silent until control is returned). Reserved for F4: `ESPERANDO_PAGO`, `PAGO_CONFIRMADO`.

**`DERIVADO_HUMANO` is a one-way door.** Everything the patient writes afterwards is `inbound.silenced`, which is correct while an operator is watching the panel and strands them when nobody is. Roadmap T6/D3 and T7 are the fixes.

State lives in `conversations.state` and only there. Valid transitions are encoded in `app/domain/conversation.py`, and they are **authoritative**: a transition the table does not declare derives the conversation to a human rather than being skipped while the reply goes out anyway (ADR 0017 — the previous behaviour let the router and the table disagree silently for two phases). Because the table and the router are two artifacts that can drift, `ROUTER_ROUTES` in `app/services/inbound.py` declares every transition the router emits and `assert_router_edges_are_declared()` runs in `create_app`: **the app refuses to boot when they disagree.** Adding a `target_state` means declaring its route.

## Knowledge bases (Google Drive/Sheets, no DB mirror)

1. **Insurer coverage**: client-maintained sheet (~87 insurers). Columns: name, acronym, attention conditions (pre-formatted for WhatsApp — **quoted verbatim, never regenerated**), requires-authorization, order validity in days, accepts photo order. Name/acronym → `ObraSoc` code mapping resolved once by a cross-reference script in F3.
2. **Studies/practices**: to be migrated by the client from AsisteClick into a sheet with `{labwin_abbreviation, alternative_names, preanalytic_requirements, required_data}`. Until then: a mock sheet with invented data in the same format.

The knowledge provider queries the Sheets API directly with an in-memory TTL cache (~5 min). If Drive is down and the cache expired → `DERIVADO_HUMANO` for queries depending on that data; never invent coverage.

## Queueing & idempotency

- `outbox` table in Postgres consumed with `FOR UPDATE SKIP LOCKED`; no Redis/broker. Outbox rows are written **in the same transaction** as the state change that originates them.
- Conversation-level serialization via Postgres advisory locks.
- Inbound dedupe: `messages.wa_message_id` UNIQUE (Meta retries webhooks). The webhook answers 200 for every well-signed payload — including status callbacks it ignores — because a non-200 makes Meta retry the whole batch; processing happens in a background task.
- The outbox consumer runs as an asyncio task inside the API process (ADR 0003); `SKIP LOCKED` already makes N consumers safe, so splitting it out later is a deployment change, not a code change.
- Delivery is **at-least-once**: for fast effects, claim, execute and mark all happen in one transaction, so a crash mid-flight leaves the item pending for retry. Handlers must be safe to re-run or guarded upstream.
- **Slow effects are the exception** (`order_extract`, `labwin_create_order`): they are claimed in the transaction, which then commits, and the pipeline runs outside it — model latency must not hold a lock or a pooled connection (ADR 0005). Their outcome commits atomically in a later transaction that also marks the item done. Note the claim is not durable: the row stays `pending` while it is processed, so **ownership holds only because a single worker runs today**. Two replicas would each pick up the same item; a lease (`status="processing"` or a pushed `next_retry_at`) is a prerequisite for scaling out.
- Every LabWin write audited in `labwin_writes`.
- `POST /Pacientes` creates on the first attempt and only **verifies before creating on a retry** (ADR 0018) — the verification window matches any protocol the patient already has from the same day, which on a first attempt silently swallows the new order.
- `DRY_RUN=true` (the default, and what production still runs): external writes (LabWin, later payments) are logged, not executed. It also puts the **pre-write gates in report-only mode** (ADR 0018): findings are still persisted to `orders.validated_data` but do not derive the conversation. The two are deliberately tied to one setting so gates block exactly when a real write can happen.

  **Staging runs `DRY_RUN=false`** since 2026-08-22 (ADR 0021): it writes for real against `mock_labwin`, which returns a genuine protocol number, and the gates block. Flipping this flag on staging therefore changes two behaviours at once, on purpose.

## Presentable maps

Checked Archify drawings of this staging runtime (architecture, FSM lifecycle, happy-path sequence) live in [`docs/archify/`](archify/README.md). They are illustrations generated from the code above; they do not replace this document, the ADRs, or `conversation.py`.
