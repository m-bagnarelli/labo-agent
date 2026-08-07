# Database schema

Postgres (Railway). SQLAlchemy 2.0 declarative + Alembic, `asyncpg` driver. Lazy loading is forbidden — explicit `selectinload` only. Table and column names in **English**.

| Table | Purpose | Key columns |
|---|---|---|
| `tenants` | One row per laboratory | name, WhatsApp identity, institutional texts |
| `sedes` | Branch config per tenant | `base_url`, `bearer_token`, opening hours, address |
| `conversations` | One per WhatsApp phone per tenant; **FSM state lives here and only here** | `wa_phone`, `tenant_id`, `sede_id` (nullable until the patient chooses), `state`, `context` JSONB (partial data), timestamps |
| `messages` | Append-only log, in/out | `wa_message_id` **UNIQUE** (webhook dedupe), direction, type, content, R2 media reference |
| `orders` | Medical orders | `extraction` JSONB (raw vision output), `validated_data` JSONB (post-gates), own state (`extracted → validated → confirmed → loaded \| failed`), `labwin_numero`, `labwin_sucursal`, F4 reserved: `payment_status`, `invoice_ref` |
| `labwin_writes` | Audit of **every** write request to LabWin (mandatory given autonomy) | payload, response, status, timestamp, `order_id` |
| `outbox` | Effect queue (WhatsApp sends, LabWin POSTs) | `type`, `payload`, `status`, `attempts`, `next_retry_at` — written in the **same transaction** as the originating state change; consumed with `FOR UPDATE SKIP LOCKED` |

Coverage and studies knowledge is **not persisted** — queried live from Google Drive/Sheets (see `docs/architecture.md`).

Retention: exact value pending with the client (proposed default 90 days) — scheduled purge of messages and media; orders and audit are kept longer.
