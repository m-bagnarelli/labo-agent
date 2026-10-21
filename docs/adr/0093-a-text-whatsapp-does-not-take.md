# ADR 0093 — A text WhatsApp does not take

**Date:** 2026-10-21 · **Status:** accepted
**Applies:** principle 3 (`DERIVADO_HUMANO` is the universal net) to outbound texts · **Builds on:** ADR 0061
(outbox, `give_up`), ADR 0085 (who wrote a human message), ADR 0090 (the 24 h window)

## Context

A `wa_send_text` that Meta refuses for good (a 4xx that is not 429) dead-lettered on its first attempt, and nobody
learned of it: `wa_send_text` was not a give-up type, no message row was written and the panel showed nothing
(audit 2026-10-21, H2). Ways it happens:

- **The 24 h window** (ADR 0090): past a day without the patient writing, Meta refuses free text (error 131047). An
  operator writing to an old case is the common one.
- **Too long:** Meta refuses a text body over 4096 characters. Nothing bounded the operator's message, and nothing
  bounded the agent's.
- **The recipient:** a number not on the test number's allowed list (131030, staging's `labdemo`), a number without
  WhatsApp (131026), no number to send from (ADR 0089), an expired token (190).
- **WhatsApp down:** retryable errors that exhaust `OUTBOX_MAX_ATTEMPTS` also dead-letter.

Two scenarios break the patient's experience. The agent's confirmation summary dies, the conversation sits in `READY`
waiting for a «sí» the patient never had a chance to give, and after 24 h the sweeper closes it as `abandoned`. Or an
operator's message dies, and the operator thinks it went out.

## Decision

1. **The operator's message is checked before it is queued.** `POST /admin/conversations/{id}/messages` trims the text.
   It answers 422 `{code: "empty_message"}` when nothing is left and `{code: "message_too_long"}` past 4096 characters
   (code points, `MAX_TEXT_LENGTH`), with a message the composer shows. The composer counts from 3596 on and will not
   send past the limit. The check is in the handler, not a Pydantic bound, because Pydantic's 422 is a list the SPA
   cannot show.
2. **A long agent text goes in pieces, split when it is queued.** `enqueue_reply` cuts a body over 4096 characters at
   the latest paragraph, line, sentence or word break that fits (`split_text`) and queues one `wa_send_text` per piece.
   The pieces leave in order, because sends are serial per conversation. Options (ADR 0078) ride on the last piece,
   which is cut short enough that their plain-text fallback still fits. A body that fits is queued untouched.
   *Why when it is queued, not when it is sent:* delivery is at-least-once. One item sending several texts would resend
   the first piece if the second failed and the item was retried, because a Meta send is not idempotent. With one item
   per piece, a retry repeats only the piece that failed.
3. **A dead text is logged in its thread.** When a `wa_send_text` dead-letters, the same transaction that marks it
   `failed` writes an outbound `messages` row of type **`undelivered`**. That row has the same `source` and
   `operator_id` as the send, and its `content` is JSON `{"text", "reason"}`: the text that did not go (options
   rendered as the thread shows them) and why, in the operator's words. Sharing the transaction means it is written
   exactly once. The reason is read off Meta's error code (131047: «Pasaron más de 24 h…»; 131030, 131026, 190), else
   Meta's own explanation. A retryable error that ran out reads «WhatsApp no respondió después de varios intentos.» A
   failure that was not Meta's answer reads that the patient may not have got it. The thread shows the bubble dimmed
   with «No le llegó. <reason>» under it, so the operator can copy the text and resend it once the patient writes.
4. **The agent's dead text derives, silently.** When the dead text was the agent's (`source == "agent"`), a second
   transaction runs `handoff.give_up(..., notify=False)`. That is the same `give_up` other dead effects run (close the
   open request as `HUMAN`, consume the patient's pending messages, drop the writing notice, bump `version`, derive),
   but it sends the patient nothing: the channel to them is what failed. A conversation a person already has keeps its
   state. A dead operator text derives nothing: the operator already has the thread, and the bubble tells them. The
   derive runs apart from the dead-letter transaction, so a bug in it cannot roll the item back to `processing` and
   send the text again on the next lease.
5. **An undelivered row is not a message the patient saw.** The model's transcript skips it (as before this ADR, when
   there was no row at all). It does not count as the latest summary or as a first reply sent. In the queue it is not
   the last message, so a patient whose answer did not go stays «Sin responder»; nor is it for the case sweeper
   (ADR 0090), which closes a request only when the bot spoke last. The Slack report shows it as «[no le
   llegó: <reason>]».

`give_up` moves from `DeskEngine` to `app/services/handoff.py`, so the worker runs it without the desk. `DeskEngine.give_up`
is now a thin wrapper, and `WRITING_NOTICE` moves along with it. With the same audit, `derive_to_human` checks the FSM
with `if … raise InvalidTransition` instead of an `assert`, which `python -O` strips (B6).

## Consequences

- No migration: `messages.type` gains a value and `content` a shape for that value only (`docs/database.md`).
- A patient whose agent reply died lands in «Necesita persona» with the reason in the thread. With nobody watching the
  panel they still wait (roadmap T7, and the alerts channel in «Slack»).
- When the first of several queued bubbles dies, the ones after it still go out. Usually they die for the same reason
  (the window, the number). Cancelling them was left out until it shows up.
- A send that dies after Meta accepted it (the database write that follows failed every time) is logged as undelivered
  and may have arrived. The reason says so.

## Alternatives considered

- **Truncate long texts** (the audit's other option): it loses the end of the message, often the question.
- **Split at send time:** rejected for the duplicate-on-retry reason above.
- **A `delivery_error` column on `messages`:** cleaner, but needs a migration, and another change owns the only
  migration in flight. The JSON shape is confined to one type and read in one helper (`undelivered_parts`), so a later
  migration can move it out without touching readers.
- **A separate «system» row with the reason:** it needs a new `source` value and grouping in the thread, and the text
  and its reason can drift apart.
- **Telling the patient «una persona te va a responder»:** the send that just failed is the channel that message would
  use.
