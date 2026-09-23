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
│   │   ├── whatsapp.py          # Cloud API: send text/media, react, mark read, download media
│   │   ├── labwin.py            # REST client per sede: get_table, find_patient, create_order
│   │   ├── storage.py           # S3-compatible media bucket (Railway; R2-migrable)
│   │   └── knowledge.py         # Coverage + studies via Google Drive/Sheets API, in-memory TTL cache
│   ├── services/                # Use cases. Orchestrate domain + providers + repositories.
│   │   ├── inbound.py           # Incoming message → dedupe → lock → FSM → reply
│   │   ├── turn.py              # decide() router (ADR 0033/0045)
│   │   ├── turn_types.py        # TurnForm, Knowledge, Gates, PolicyDecision
│   │   ├── turn_parse.py        # Pure slot parsers (DNI, sede, particular)
│   │   ├── turn_faq.py          # Hours / coverage / prep FAQ mixin
│   │   ├── turn_slots.py        # Slot libretto + compute_needed chain
│   │   ├── turn_coverage.py     # Coverage settlement + Nomen match
│   │   ├── compose.py           # WhatsApp line from ReplyBrief (ADR 0043)
│   │   ├── render.py            # apply ReplyBrief: compose_reply + cite_verbatim
│   │   ├── extraction.py        # Order photo → structured data (vision) + image pre-processing
│   │   ├── coverage.py          # Insurer matching (exact/unique prefix; ADR 0049–0051)
│   │   ├── order_intent.py      # Deterministic detection of order announcements in text
│   │   ├── gates.py             # Pre-write gates (validation against Nomen/ObraSoc) — F3
│   │   ├── intake.py            # Patient confirmation → outbox → POST to LabWin — F3
│   │   ├── security.py          # Deterministic prompt-injection refusal, pre-LLM
│   │   ├── reset.py             # /reset wipe (non-prod); ack is a reaction, not text (ADR 0046)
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
INICIO → COLLECTING → EXTRACTING → READY → WRITING → DONE
```

Conversation state is the request's status (ADR 0034). General chat is
`INICIO` (no open request) or `DONE` (a write already landed). Wizard names
(`ESPERANDO_ORDEN`, `ELIGIENDO_SEDE`, `CONFIRMANDO_ALTA`, …) were mapped away;
the paper is the `requests` row. Sede is still asked before the DNI — that
order lives in `RequestForm.compute_needed` and `_advance_flow`
(`turn_slots`), not in the state name. `pending_question` names which slot
this utterance answers; it is not a second router (ADR 0045).

A photo restarts extraction from every state that can still receive one,
`DONE` included. Declining the confirmation asks which field to correct and
returns to `COLLECTING`. A second photo while `EXTRACTING` is acked and
ignored. Text while `EXTRACTING` or `WRITING` is stored and otherwise
silent: the photo ack or the outcome is the next WhatsApp line (ADR 0047).

Cross-cutting states reachable from anywhere: `DERIVADO_HUMANO` (universal
safety net), `CONTROLADO_POR_HUMANO` (operator took over; the LLM stays
silent until control is returned). Reserved for F4: `ESPERANDO_PAGO`,
`PAGO_CONFIRMADO`. `return_control` resumes the open request's status
(`COLLECTING` / `READY` / `EXTRACTING` / `WRITING`); a missing, `HUMAN` or
`NONE` paper lands on `INICIO`, and a finished alta on `DONE` (ADR 0035).
There is no auto-resume from `DERIVADO_HUMANO` without an operator.

**`DERIVADO_HUMANO` is a one-way door.** Everything the patient writes
afterwards is `inbound.silenced`, which is correct while an operator is
watching the panel and strands them when nobody is. Roadmap T6/D3 and T7
are the fixes.

State lives in `conversations.state` and only there. Valid transitions are
encoded in `app/domain/conversation.py`, and they are **authoritative**: a
transition the table does not declare derives the conversation to a human
rather than being skipped while the reply goes out anyway (ADR 0017).
`ALLOWED_ACTS` declares every dialogue act `decide()` may apply in a given
status, and `assert_acts_declared()` runs in `create_app`: **the app
refuses to boot when the policy can emit an act the table does not allow**
(ADR 0034, same spirit as the old `ROUTER_ROUTES` gate). `_apply_decision`
fails closed on a disallowed act.

## Knowledge bases (Google Drive/Sheets, no DB mirror)

1. **Insurer coverage**: client-maintained sheet (~87 insurers). Columns: name, acronym, attention conditions (pre-formatted for WhatsApp — **quoted verbatim, never regenerated**), requires-authorization, order validity in days, accepts photo order. Name/acronym → `ObraSoc` code mapping resolved once by a cross-reference script in F3.
2. **Studies/practices**: to be migrated by the client from AsisteClick into a sheet with `{labwin_abbreviation, alternative_names, preanalytic_requirements, required_data}`. Until then: a mock sheet with invented data in the same format.

The knowledge provider queries the Sheets API directly with an in-memory TTL cache (~5 min). If Drive is down and the cache expired → `DERIVADO_HUMANO` for queries depending on that data; never invent coverage.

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

## Presentable maps

Checked Archify drawings of this staging runtime (architecture, FSM lifecycle, happy-path sequence) live in [`docs/archify/`](archify/README.md). They are illustrations generated from the code above; they do not replace this document, the ADRs, or `conversation.py`.
