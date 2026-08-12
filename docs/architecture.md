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
│   └── admin/                   # Endpoints for Retool (list, view, write as human, take/return control)
├── mock_labwin/                 # FastAPI server mimicking the Biodata API (invented data)
├── migrations/                  # Alembic
├── tests/
└── docs/
```

Layering rule: `domain` imports nothing from the app; `providers` talk to one external system each; `services` orchestrate and own transactions; the LLM never calls LabWin — the FSM and gates (deterministic code) decide every transition and write.

## Conversation FSM (minimum states)

```
INICIO → CONSULTA_GENERAL | ESPERANDO_ORDEN → EXTRAYENDO → VERIFICANDO_COBERTURA
       → PIDIENDO_DATOS → CONFIRMACION_PACIENTE → CARGANDO_LABWIN → CONFIRMADA
```

Cross-cutting states reachable from anywhere: `DERIVADO_HUMANO` (universal safety net), `CONTROLADO_POR_HUMANO` (operator took over; the LLM stays silent until control is returned). Reserved for F4: `ESPERANDO_PAGO`, `PAGO_CONFIRMADO`.

State lives in `conversations.state` and only there. Valid transitions are encoded in `app/domain/conversation.py`.

## Knowledge bases (Google Drive/Sheets, no DB mirror)

1. **Insurer coverage**: client-maintained sheet (~87 insurers). Columns: name, acronym, attention conditions (pre-formatted for WhatsApp — **quoted verbatim, never regenerated**), requires-authorization, order validity in days, accepts photo order. Name/acronym → `ObraSoc` code mapping resolved once by a cross-reference script in F3.
2. **Studies/practices**: to be migrated by the client from AsisteClick into a sheet with `{labwin_abbreviation, alternative_names, preanalytic_requirements, required_data}`. Until then: a mock sheet with invented data in the same format.

The knowledge provider queries the Sheets API directly with an in-memory TTL cache (~5 min). If Drive is down and the cache expired → `DERIVADO_HUMANO` for queries depending on that data; never invent coverage.

## Queueing & idempotency

- `outbox` table in Postgres consumed with `FOR UPDATE SKIP LOCKED`; no Redis/broker. Outbox rows are written **in the same transaction** as the state change that originates them.
- Conversation-level serialization via Postgres advisory locks.
- Inbound dedupe: `messages.wa_message_id` UNIQUE (Meta retries webhooks). The webhook answers 200 for every well-signed payload — including status callbacks it ignores — because a non-200 makes Meta retry the whole batch; processing happens in a background task.
- The outbox consumer runs as an asyncio task inside the API process (ADR 0003); `SKIP LOCKED` already makes N consumers safe, so splitting it out later is a deployment change, not a code change.
- Delivery is **at-least-once**: claim, execute and mark all happen in one transaction, so a crash mid-flight leaves the item pending for retry. Handlers must be safe to re-run or guarded upstream.
- Every LabWin write audited in `labwin_writes`.
- `DRY_RUN=true` (default outside prod): external writes (LabWin, later payments) are logged, not executed.
