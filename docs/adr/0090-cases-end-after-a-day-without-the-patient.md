# ADR 0090 — A case ends after a day without the patient

**Date:** 2026-10-20 · **Status:** accepted
**Does not change:** one conversation per laboratory, number and patient (ADR 0089), the request form as the only
store of request facts (ADR 0034/0061), «Finalizar» (ADR 0065), `/reset` (ADR 0016/0046) beyond starting a fresh case

## Context

A conversation never ended. A patient who asked for a hemograma in March and wrote again in May found the same thread:
the agent read the last 60 messages, so the old order and questions were in its context; a request left half-way was
still open and resumed; no welcome; the dossier and «Consultó» mixed both visits. Nothing closed a request the patient
abandoned, so it sat «En curso» forever.

Mariano asked for the standard practice of products of this kind. Help desks agree on one shape (checked 2026-10-20):

- **Inactivity closes the case, not the conversation.** respond.io auto-closes after 24 h by default (30 min to 14
  days); Zendesk moves solved tickets to closed after 4 days; Intercom closes inactive conversations.
- **The clock runs only while the customer owes the answer.** respond.io starts it on a teammate's message, not a
  bot's or a workflow's; Intercom's «customer unresponsive» needs the last message to be a teammate's, and its bot has
  its own inactivity settings.
- **A customer back after the close gets a new case** linked to the old one (Zendesk's follow-up ticket), and the old
  one stays in the history.
- **At most one nudge before closing** (Intercom's reminder template), never a chain.
- **WhatsApp's customer service window:** 24 h after the customer's last message, a business may only send approved
  templates. Past it, the bot could not continue the conversation anyway.

## Decision

1. **`CASE_IDLE` = 24 h** (`app/domain/conversation.py`), WhatsApp's window. The same value closes requests and starts
   cases.
2. **A case starts** at a patient message whose previous one is older than `CASE_IDLE`, when the conversation is in
   general chat (`INICIO` or `DONE`): `conversations.case_started_at` takes that message's time (`IngestService`), and
   a `DONE` conversation moves to `INICIO` (the earlier alta is history). New conversations start at their creation;
   existing ones were backfilled to it. `/reset` starts a fresh case.
3. **The agent reads only the current case**: history since `case_started_at` (still capped at 60), and the previous
   request only if it belongs to the case. A new case has no history, so it is welcomed again (ADR 0072's first
   touch); the «reply already queued» guard against a double welcome counts only the case's outbox rows.
4. **A request the bot holds closes after `CASE_IDLE` without the patient**: `COLLECTING` or `READY`
   (`EXPIRABLE_STATES`), and only when the bot spoke last: a patient message left unanswered is the lab's debt (the
   watchdog's, T7), not an abandonment. `CaseSweeper` runs `expire_idle_cases` every 5 minutes in the API process, next
   to the outbox worker (ADR 0003). The ingest path closes it too when the patient writes before the sweep saw it, so
   the new case never resumes an old request without its context. A close sets the request to `ABANDONED` (a closed status: the
   one-open-request index leaves it out), marks older unanswered messages handled, records a `case_resolutions` row
   with outcome `abandoned` and no operator, moves the conversation to `INICIO` and bumps `version`. Nothing is sent to
   the patient. The queue shows it under «Cerradas» (ADR 0065 amendment).
5. **A person's case never closes by time.** `DERIVADO_HUMANO` and `CONTROLADO_POR_HUMANO` stay until someone
   finalizes them, and a patient who writes again keeps the same case so the operator keeps the context.
   `EXTRACTING` / `WRITING` are the system's own and belong to the watchdog (T7). Past the window the thread warns the
   operator: «Fuera de las 24 h de WhatsApp: … no deja mandarle un mensaje hasta que vuelva a escribir»
   (`ConversationOut.last_inbound_at`).
6. **General chat ends too.** A conversation with no request (a question about hours, an insurer, a study) or after an
   alta closes in the queue `CASE_IDLE` after the patient's last message: `closed_at` = that message + 24 h, so it
   leaves «En curso» for «Cerradas» with no row written. Most conversations are only a question.
7. **The dossier is the current case**: a closed request, an order or a close from before `case_started_at` is not
   shown (still in the thread), and «Consultó» reads only the case's turns.
8. **`abandoned` is not an operator outcome**: «Finalizar» refuses it, and the panel shows it as «Abandonado (24 h sin
   respuesta)» by «Cierre automático».

## Consequences

- A patient who leaves a request half-way loses it after a day and starts over. That is the window anyway: past it
  the bot could not have asked for the missing data.
- A patient who comes back within the day stays in the same case, even after an alta or a «Finalizar».
- No reminder before the close yet; one nudge a few hours before, inside the window, is a later step.
- Golden: `Later(hours)` moves a scenario's clock and runs the sweep; `returns_after_a_day_starts_a_new_case` checks
  the abandoned request and the second welcome (`Expect.greetings`).
