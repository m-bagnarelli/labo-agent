# ADR 0092 — Patient data out of telemetry

**Date:** 2026-10-21 · **Status:** accepted
**Amends:** ADR 0061 §9 (the promise «digit runs masked … in Langfuse too» is now kept)
**Does not change:** what is stored in Postgres (`messages`, `orders.extraction`, `turn_debug`), what the operator panel
shows, what the model receives

## Context

The 2026-10-21 audit (H1, H3, H8) found patient health data leaving the process in clear, against ADR 0061 §9 and
the docstrings that described the code:

- **Langfuse.** The client's `mask` hook only replaced phone-shaped numbers (10–15 digits). A DNI typed in the chat
  («mi dni es 30111222») reached the `desk-turn` trace, and the vision trace `extract-order-image` carried the whole
  `OrderExtraction`: patient name, DNI, birth date, credential, doctor.
- **Sentry.** `send_default_pii=False` was the only setting. The SDK's defaults are `max_request_body_size="medium"`
  and `include_local_variables=True`, and the Starlette integration attaches the JSON request body to an error event
  regardless of `send_default_pii`: a 500 in `/webhook/whatsapp` would ship Meta's payload (the patient's text, phone
  and profile name) and every frame's locals. The comment said the opposite. At the same time structlog wrote to
  stdout without going through stdlib `logging`, so no `log.exception` of the outbox worker, the case sweeper or a desk
  tool ever reached Sentry.
- **Logs.** `whatsapp.sent`, `whatsapp.sent_options` and `whatsapp.reacted` logged the patient's phone; the unused
  `LabWinProvider.find_patient` logged the DNI.

Health data is «dato sensible» under Ley 25.326 (art. 2), so what reaches a third party (Langfuse, Sentry, Railway's
log store, Slack) should be the minimum needed to operate. The established practice:

- **Sentry, «Scrubbing Sensitive Data» (Python SDK docs):** leave `send_default_pii` off, set
  `max_request_body_size="never"` and `include_local_variables=False` when bodies or locals can hold personal data,
  and scrub the rest in `before_send` / `before_send_transaction`. The option names and defaults were checked in the
  installed SDK (`sentry_sdk/consts.py`, `integrations/starlette.py`).
- **Langfuse, «Masking of sensitive LLM data»:** a `mask` function on the client, applied to every observation's
  input, output and metadata before export (checked in the installed SDK, `langfuse/_client/span.py`).
- **OWASP Logging Cheat Sheet:** do not record health data, personal identifiers or contact details in logs; log an
  internal identifier instead.

## Decision

1. **One redactor, `app/redact.py`,** used by every channel that ships data out: Langfuse (`mask=redact`), Sentry
   (`before_send`), the Slack report transcript (`redact_text`, same output as before). It masks
   - phone numbers as `[tel]`;
   - every other digit run as `[num]` (DNI, credential, birth date, prices and codes alike — the same rule
     `turn_debug` already used), tolerating «30.111.222»;
   - the vision output's identity fields — `patient_full_name`, `document_number`, `credential_number`, `birth_date`,
     `doctor_name` — as `[redacted]`, both as dict keys and inside text: JSON (a vision reply that did not parse goes
     to Langfuse as raw text, possibly cut mid-value) or a single-quoted dict repr in an exception message. An
     absent field stays null, so a trace still shows what was read.

   It keeps readable what makes a trace useful: UUIDs (conversation, request — the correlation keys), study and
   insurer names, document type, tool names, stop reasons, token usage and model parameters. `turn_debug` keeps
   `mask_digit_runs` unchanged.
2. **Sentry:** `max_request_body_size="never"`, `include_local_variables=False`, and `before_send` /
   `before_send_transaction` that drop any request body and cookies and run the redactor over exception messages, log
   messages, breadcrumbs, extras and the URL. Event ids, stack frames (file, function, line, source context) and tags
   are left alone.
3. **Errors in logs reach Sentry.** When Sentry is configured, a structlog processor sends every `error` /
   `exception` line to Sentry — the exception when there is one, else the event name as a message — with the line's
   fields as extras (redacted by `before_send`) and the event name as the `log_event` tag. It runs before
   `format_exc_info`. It was chosen over `capture_exception` calls in each `except` because it covers every current
   and future `log.exception` with no change at the call sites. No double report: an exception logged and then
   re-raised into the request integration is the same object, which Sentry's dedupe integration drops the second time;
   structlog does not reach stdlib `logging`, so the logging integration does not see these lines.
4. **Logs carry identifiers, never the phone.** The WhatsApp provider logs the `wa_message_id` only; the outbox
   worker binds the item's `conversation_id` (structlog contextvars) around each item, so provider lines inherit it.
   `LabWinProvider.find_patient` is deleted (no caller). The database engine runs with `hide_parameters=True`: a
   failed statement's error text otherwise carries its bind values (a patient's message, an order's extraction), and
   with item 3 that text now goes to Sentry as well as to the logs. Logs are not run through the redactor: masking
   every digit would break the ids they exist to carry, so the rule is enforced where a line is written.

## Consequences

- Langfuse traces show `[num]` for every number, including the laboratory's hours and addresses in the system prompt
  and the practice codes in tool results; the same trade-off `turn_debug` made in ADR 0061.
- **Not masked:** a name or address the patient types as free text, and any other free-text identity, cannot be
  recognized without a model of its own; it still reaches the `desk-turn` trace. Removing it needs either named-entity
  recognition or leaving message text out of traces altogether; neither is done here. Deleting old traces is the
  retention policy's job (assumption #5).
- Sentry now gets the worker's dead letters, give-up failures, tool failures and sweeper failures, which feeds the
  Sentry → Slack alert rule in `docs/runbook.md`. Volume is one event per `error` line; Sentry groups them by exception
  or by event name.
- What was already sent to Langfuse or Sentry before this change stays there; whether staging had those keys while it
  served real patients is to be checked by hand in Railway, and old traces deleted in Langfuse if so.
