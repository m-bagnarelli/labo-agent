# Database schema

Postgres (Railway). SQLAlchemy 2.0 declarative + Alembic, `asyncpg` driver. Lazy loading is forbidden — explicit `selectinload` only. Table and column names in **English**.

| Table | Purpose | Key columns |
|---|---|---|
| `tenants` | One row per laboratory | name, WhatsApp identity, institutional texts |
| `sedes` | Branch config per tenant | `base_url`, `bearer_token`, opening hours, address |
| `operators` | Humans who log into `/admin-ui/` (ADR 0028) | `tenant_id`, username unique across the product (case-insensitive), scrypt `password_hash`. N rows per laboratory. Seeded from `ADMIN_UI_*` env, never from `tenants.json` |
| `conversations` | One per WhatsApp phone per tenant; **conversation FSM state** (`state`) plus draft context | `wa_phone`, `tenant_id`, `sede_id` (nullable until the patient chooses), `state` (mirrors the open request's status while a pedido is in flight — ADR 0034), `context` JSONB (partial data — see the scratchpad note below), `version` (bumped by every applied turn; optimistic check — ADR 0061), timestamps |
| `messages` | Append-only log, in/out — content never changes (only `handled_at` is set once); the only delete is the non-prod `/reset` command (ADR 0016), which wipes a whole conversation at once | `wa_message_id` **UNIQUE** (webhook dedupe), direction, type, content, `media_ref` (Meta media id; the Railway S3 object key is derived — ADR 0009), `handled_at` (inbound only: set when a turn consumed the message; NULL rows are the unanswered burst — ADR 0061) |
| `orders` | Medical orders | `extraction` JSONB (raw vision output), `validated_data` JSONB (post-gates), own state (`extracted → confirmed → loaded \| failed`; `validated` is defined in `OrderStatus` but **never assigned** — the gates persist their findings to `validated_data` without moving the status), `labwin_numero`, `labwin_sucursal`, F4 reserved: `payment_status`, `invoice_ref` |
| `requests` | One study intake (photo path or sin-orden). **The durable paper** — request lifecycle lives here (ADR 0034) | `status` (`COLLECTING` \| `EXTRACTING` \| `READY` \| `WRITING` \| `DONE` \| `HUMAN` \| `NONE`; open intake statuses map 1:1 onto `conversations.state` while the pedido is in flight), `kind` (`order_photo` \| `estudio_sin_orden`), `slots` JSONB `{practices, coverage, particular, sede_id, dni, has_order}` each `{value, source, at}`, `needed` text[], `confirm`, `order_id` nullable FK, `attempts` JSONB (failed validations per field), `confirmation_hash` + `summary_sent_at` (guard for `confirm_order` — ADR 0061). Partial unique index: one open request per conversation. `return_control` resumes from this row (ADR 0035) |
| `turn_debug` | Per-turn agent record for the operator dossier. Tools engine (ADR 0061): `haiku` holds `{engine: "desk", status, reason, reply, transcript: [{text, tools: [{name, input, result, error}]}], followups: [...]}` with digit runs masked; the photo outcome turn is appended to the photo's row under `followups`. Rows from before ADR 0061 keep the Haiku/Jev shape below (ADR 0039 / 0043). Not Langfuse. | `inbound_message_id` unique FK to `messages`, `patient_text` (digits as `[num]`), `haiku` JSONB (`status`, `call`, `prompt`, `response`, optional `render` for `compose_reply`), `jev` JSONB (`status` pending\|ok\|timeout\|error\|disabled, prompt, response, choice, confidence, `probabilities` as the full Choice map of floats — ADR 0041; no Noul `no_order`). Newest-first on the dossier; the SPA opens a large `<dialog>` with three calls (interpret, compose, Jev) and lists Choice options from the stored TypeSafe prompt, with % from `probabilities`. Digit redaction never walks Jev scores. `/reset` deletes these before `messages`. |
| `labwin_writes` | Audit of **every** write request to LabWin (mandatory given autonomy) | payload, response, `status` (`started` committed before the POST, then `success` \| `failed`; `dry_run`), timestamp, `order_id`. A `started`/`failed` row makes the next run verify before creating (ADR 0018/0061) |
| `outbox` | Effect queue (conversation turns, WhatsApp sends, extractions, LabWin POSTs) | `type`, `conversation_id` (FK, set from the payload on enqueue), `payload`, `status` (`pending` \| `processing` \| `done` \| `failed`), `locked_until` (lease while `processing`), `attempts`, `next_retry_at` — written in the **same transaction** as the originating state change; claimed with `FOR UPDATE SKIP LOCKED`. Partial unique index: one pending `conversation_turn` per conversation (ADR 0061) |

### `conversations.context["scratchpad"]`

The draft of what the patient has already told us, before the request is its own row (ADR 0032; the model is `app/domain/scratchpad.py`, the only writer is `app/services/inbound.py`). Six optional fields — `sede`, `dni`, `insurer`, `has_order`, `particular`, `practices` — each `{"value": …, "source": "stated" | "inferred" | "from_order", "at": ISO-8601}`, under a `"version": 1` literal.

```json
{"scratchpad": {"version": 1,
  "sede": {"value": "wilde", "source": "inferred", "at": "2026-09-19T23:41:02Z"},
  "dni":  {"value": "30111222", "source": "stated", "at": "2026-09-19T23:41:40Z"}}}
```

- `value` is **validated**, not verbatim: a sede id (not the mention), digits that passed the DNI rules, a coverage-sheet entry name.
- `source` decides what may overwrite what and whether a question is skipped or confirmed with a yes/no. Precedence lives in `_outranks`, not in the callers.
- Unreadable or future-version JSON degrades to an empty scratchpad (`scratchpad.unreadable` in the logs), never to an error: the cost is one question asked again.
- It holds a document number, so it is **PHI**: `scratchpad.captured` logs field names and sources, never values, and the panel shows it only inside the conversation dossier.
- Cleared by `/reset` along with the rest of `context` (ADR 0016). Phase 5 copied these fields into `requests.slots` (sources included) when a request opens; the key remains for facts said before there is a request.

No migration introduced it and none is needed to remove it: `context` is JSONB.

Coverage and studies knowledge is **not persisted** — queried live from Google Drive/Sheets (see `docs/architecture.md`).

No cascades: not one foreign key in this schema declares `ON DELETE CASCADE`, so anything that deletes rows must walk the children itself — `outbox` (`conversation_id`) → `labwin_writes` → `requests` → `orders` → `turn_debug` → `messages`.

**Retention is not implemented** — there is no purge worker and no scheduled job; nothing in this database expires today. The intended policy, once the retention window is agreed with the client (proposed default 90 days): purge messages and media, keep orders and the audit trail longer.
