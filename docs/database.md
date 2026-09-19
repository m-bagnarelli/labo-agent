# Database schema

Postgres (Railway). SQLAlchemy 2.0 declarative + Alembic, `asyncpg` driver. Lazy loading is forbidden — explicit `selectinload` only. Table and column names in **English**.

| Table | Purpose | Key columns |
|---|---|---|
| `tenants` | One row per laboratory | name, WhatsApp identity, institutional texts |
| `sedes` | Branch config per tenant | `base_url`, `bearer_token`, opening hours, address |
| `operators` | Humans who log into `/admin-ui/` (ADR 0028) | `tenant_id`, username unique across the product (case-insensitive), scrypt `password_hash`. N rows per laboratory. Seeded from `ADMIN_UI_*` env, never from `tenants.json` |
| `conversations` | One per WhatsApp phone per tenant; **FSM state lives here and only here** | `wa_phone`, `tenant_id`, `sede_id` (nullable until the patient chooses), `state`, `context` JSONB (partial data), timestamps |
| `messages` | Append-only log, in/out — never updated; the only delete is the non-prod `/reset` command (ADR 0016), which wipes a whole conversation at once | `wa_message_id` **UNIQUE** (webhook dedupe), direction, type, content, `media_ref` (Meta media id; the Railway S3 object key is derived — ADR 0009) |
| `orders` | Medical orders | `extraction` JSONB (raw vision output), `validated_data` JSONB (post-gates), own state (`extracted → confirmed → loaded \| failed`; `validated` is defined in `OrderStatus` but **never assigned** — the gates persist their findings to `validated_data` without moving the status), `labwin_numero`, `labwin_sucursal`, F4 reserved: `payment_status`, `invoice_ref` |
| `labwin_writes` | Audit of **every** write request to LabWin (mandatory given autonomy) | payload, response, status, timestamp, `order_id` |
| `outbox` | Effect queue (WhatsApp sends, LabWin POSTs) | `type`, `payload`, `status`, `attempts`, `next_retry_at` — written in the **same transaction** as the originating state change; consumed with `FOR UPDATE SKIP LOCKED` |

Coverage and studies knowledge is **not persisted** — queried live from Google Drive/Sheets (see `docs/architecture.md`).

No cascades: not one foreign key in this schema declares `ON DELETE CASCADE`, so anything that deletes rows must walk the children itself — `outbox` (linked only by `payload->>'conversation_id'`, no FK at all) → `labwin_writes` → `orders` → `messages`.

**Retention is not implemented** — there is no purge worker and no scheduled job; nothing in this database expires today. The intended policy, once the retention window is agreed with the client (proposed default 90 days): purge messages and media, keep orders and the audit trail longer.
