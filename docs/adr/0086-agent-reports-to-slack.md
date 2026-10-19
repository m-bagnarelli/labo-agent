# ADR 0086 — Operators report the agent to the team, in Slack

**Date:** 2026-10-18 · **Status:** accepted (increment 1: reports)
**Does not change:** the outbox contract (ADR 0005/0061), `/reset` (ADR 0016), `DRY_RUN` (ADR 0018)

## Context

When an operator sees the agent misread an order or answer something wrong, they had no way to tell the team: it got
lost, or arrived as a loose WhatsApp. Mariano wants a button in the console that sends the conversation and an
optional note, and a place where he and his partners receive, discuss and follow up on these reports. That place should
later carry other notices a developer or partner must know (dead letters, failure handoffs, LabWin errors, deploys).

## Decision

1. **Slack, with a bot token.** Sentry and Railway already integrate with Slack natively, so errors and deploys reach
   the same workspace without code. We use `chat.postMessage` with a bot token rather than an Incoming Webhook: a webhook
   returns no `ts`, and the transcript goes in the summary's thread so the channel stays readable. It is plain `httpx`
   (`app/providers/slack.py`), with no new dependency. One token serves every channel. `SlackChannel` names them
   (`REPORTS` now).
2. **A report is a row with its own snapshot.** `POST /admin/conversations/{id}/report` (`{note?}`, any state, no
   lock) writes `agent_reports`: tenant, conversation, operator (null for the bearer), note (≤ 2000), and `snapshot`
   (state, sede, the form's status/slots/needed, every message, the `turn_debug` records). The conversation keeps
   moving, and `/reset` wipes it; the report keeps what the operator saw. It has foreign keys only to tenant,
   conversation and operator. **Reports survive `/reset`.**
3. **Delivered by the outbox.** The same transaction enqueues `slack_report` with `{report_id}` and no
   `conversation_id`, so the reset's outbox purge leaves it. The worker posts the summary (environment, lab/sede, state,
   who, the note, and a link `ADMIN_UI_PUBLIC_URL#/conversaciones/<id>`), saves `slack_ts`, then posts the transcript in
   the thread in ≤ 3500-character replies. A retry never re-posts the summary; at worst a thread reply repeats. Slack
   errors follow WhatsApp's semantics: network, 5xx, 429 and Slack's transient errors back off, while a bad token or an
   unknown channel fails at once. `slack_report` is **not** a give-up type: a dead Slack post never hands a patient
   to a person.
4. **The full transcript goes to Slack, masked.** Mariano chose the whole conversation over an excerpt or a bare link,
   knowing it is health data leaving to a third party. Phones become `[tel]`, every other digit run (DNI, member
   numbers) becomes `[num]`, and media never leaves (`[foto]`, `[pdf]`). The note is masked the same way. The snapshot
   in Postgres keeps the text as stored, inside the same trust boundary as `messages`.
5. **Not gated by `DRY_RUN`.** Production runs `DRY_RUN=true` and reports must still arrive: Slack is internal, not a
   write to a laboratory. With no token or no channel, nothing is posted, the item finishes, and the log says
   `slack.disabled`. Every summary starts with `[environment]`, so staging noise never passes for production.
6. **Tracking lives in Slack** for now: the team discusses in the thread and marks a report ✅. The panel has no
   «Reportes» list.

## Consequences

- Setup per environment: a Slack app with `chat:write`, the bot invited to the channel, and `SLACK_BOT_TOKEN`,
  `SLACK_REPORTS_CHANNEL` (channel id) and `ADMIN_UI_PUBLIC_URL` (`docs/runbook.md`).
- The console has a flag icon in the thread header and a `#/conversaciones/<id>` deep link. A link opened with another
  lab's session gets the usual 404.
- Increment 2: a `SlackChannel.ALERTS` channel for domain notices, enqueued through the outbox (dead letters,
  `give_up`, failed LabWin writes). Sentry → Slack and Railway → Slack are configured in those tools, not here.
- Later, if Slack falls short: reporting one message from its bubble, and a «Reportes» list with a status.
