# ADR 0095 — Failure alerts for the developers, in Slack

**Date:** 2026-10-21 · **Status:** accepted
**Amends:** ADR 0086 (increment 2 of its roadmap track) · **Does not change:** the outbox contract (ADR 0005/0061), `DRY_RUN` (ADR 0018)

## Context

Nothing told the team when something broke. A dead-lettered turn, a LabWin write that failed or WhatsApp refusing
every text (an expired token) only showed as a handed-off conversation in the panel or a line in Railway's logs. The
2026-10-21 audit found that worker errors never reached any alerting tool, and on the same day a failed staging deploy
went unnoticed for hours.

Mariano set the scope: **Slack is the developers' channel, not the laboratory's.** It carries what the builders must
know — failures — never operational notices for the front desk (an unattended case belongs in the operator panel).
Alerts run in staging and production, each in its own channel; staging serves real patients through a lent number.

## Decision

1. **Four alerts, raised by code** (`app/services/alerts.py`):
   - `dead_letter` — an outbox item gave up after its retries; for a turn, a photo or a LabWin write, the patient was
     handed to a person (ADR 0020).
   - `labwin_write_failed` — the alta did not reach LabWin (`DeskEngine.process_write`).
   - `whatsapp_refused` — Meta refused a text for good (ADR 0093). Code 190 (expired or invalid token) says that no
     message goes out until `WA_ACCESS_TOKEN` changes. Code 131047 (past the 24 h window, ADR 0090) is the
     conversation's, not a failure: no alert, the thread already says it.
   - `queue_stuck` — due items wait more than `QUEUE_STUCK_MINUTES` (10) past their time: the worker is down or
     wedged.
2. **Durable where it can be, direct where it must be.** The first three are a `slack_alert` outbox item written in
   the transaction that records the failure, so a Slack outage loses none. The stuck queue cannot travel through the
   queue it reports on: `QueueWatch`, a loop in the API process next to the worker and the case sweeper (ADR 0003),
   posts it directly, again every 30 minutes while it lasts, and once more when the queue moves. A dead process is
   Railway's alert to give (configured in Railway, no code).
3. **Grouped, like any alerting tool.** One message per kind (`key`: the kind, plus the item type or Meta's code) every
   15 minutes; the next one adds «+N iguales desde el último aviso». This is Alertmanager's `group_interval` /
   `repeat_interval` and Sentry's alert-rule action interval, kept to what a small team reads: no paging, no
   escalation.
4. **Nothing about the patient leaves.** An alert carries the kind, the environment, the laboratory slug, the error
   passed through the redactor (ADR 0092) and cut to 300 characters, and a link to the conversation in the panel
   (`ADMIN_UI_PUBLIC_URL`). The payload key is `conversation`, not `conversation_id`, so the item is never serial and
   `/reset` leaves it (like `slack_report`).
5. **Off unless configured.** `SLACK_ALERTS_CHANNEL` (a channel id) and the existing `SLACK_BOT_TOKEN`. Without both,
   no `slack_alert` rows are written and the watch posts nothing. Slack's own items (`slack_report`, `slack_alert`)
   never alert: a dead post would loop.

## Consequences

- The team hears of dead letters, LabWin failures, refused sends and a stuck queue within minutes, in Slack.
- Exceptions with stack traces stay out of scope until Sentry is configured (its Slack integration covers them; the
  code already forwards errors, ADR 0092). Mariano chose not to set Sentry up for now (2026-10-21).
- Deploy failures and crashes come from a Railway project webhook (an Incoming Webhook of our Slack app). A red CI on
  `main` is posted by a `notify-failure` job in CI with the same bot, instead of GitHub's Slack app: no third-party
  install, one bot in the channel (`docs/runbook.md`).
- Held-back alerts are counted only when the next one of their kind goes out; a single burst followed by silence shows
  as one message.
- Two alerts of one kind delivered at the same instant can both post (alerts are not serial). Accepted: it is noise,
  not loss.

## Sources

- Prometheus Alertmanager, *Configuration* — `group_wait`, `group_interval`, `repeat_interval`.
- Sentry, *Alerts* — issue alert rules and their action interval («perform actions at most once every …»).
- The watchdog («dead man's switch») pattern: an independent check that the queue moves, rather than alerting from
  inside the component that may be stuck.

## Amendment 2026-10-24 — `model_account`: Anthropic refuses our account

A fifth kind. On 2026-10-24 staging ran out of Anthropic credits: vision answered 400 «credit balance is too low»,
`_rejects_photo` took every non-retryable vision error for the photo's fault, and the patient was asked for another
photo, then handed off as «unreadable» — with no alert, because a rejected photo is not a failure and a turn that hits
the same error derives with only an `INFO` line. Every patient would have gone to a person in silence.

- `LLMError.account` marks what is about our account, not the request: 401, 403, 404 (a model we may not use) and a
  400 whose message names the credit balance — Anthropic sends that as a plain `invalid_request_error`, so the message
  is the only signal.
- Such a failure never rejects the photo. The extraction hands off at once (no retry can help) and a turn hands off as
  before; both raise `model_account` («Anthropic rechaza la cuenta»: no order is read and no turn answered until the
  credits, `ANTHROPIC_API_KEY` or the model are fixed), keyed on the kind alone, so a burst is one message, and log
  `desk.model_account_refused` at `error` for Sentry. Same pattern as Meta's code 190 under `whatsapp_refused`.

**Amended by ADR 0109 (2026-12-16):** `labwin_write_failed` is removed — nothing is written to LabWin. Four kinds
remain: `dead_letter`, `whatsapp_refused`, `model_account`, `queue_stuck`.
