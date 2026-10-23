# ADR 0099 — A message that lands mid-turn supersedes the turn

**Date:** 2026-10-23 · **Status:** accepted
**Builds on:** «Bursts are one turn» (`TURN_DEBOUNCE_SECONDS` / `TURN_MAX_WAIT_SECONDS`), `StaleTurn` and its requeue ·
**Does not change:** the debounce (2 s), what a turn reads (every unhandled inbound message), the LabWin write path

## Context

On staging (2026-10-23) a patient answered «Si» to «¿Querés atenderte como particular?» and, 6 s later, «Cuánto
sale ?». The debounce had closed after 2 s, so the turn for «Si» was already running the model when the second
message arrived. It replied «¿Me pasás tu número de DNI?»; a second turn then sent the prices and asked for the DNI
again. Two bubbles, one of them already out of date.

A longer debounce only moves the edge: catching a 6 s gap needs a 6 s wait on every reply, also for the patient
who sends one message. Coalescing gateways that did that drew complaints for exactly that latency.

## Decision

When the turn applies its outcome, it looks for inbound messages that are still unhandled and were not in its
burst. If there is one, the turn raises `StaleTurn` before anything is saved or sent: no reply, no form change, its
messages stay unhandled. The worker requeues it, folded into the pending turn the new message created, and that turn
answers the whole burst («Si» + «Cuánto sale ?») once.

The cap is time, not a count: a turn supersedes only while its burst's first message is younger than
`TURN_SUPERSEDE_SECONDS` (20 s; 0 turns it off). A patient who keeps typing still gets an answer about 20 s after
their first unanswered message. A turn with no burst of its own (the turn after an order is read) supersedes
whenever a message is waiting: the next turn reads the order again with that message.

## Sources

- In-flight coalescing, the pattern adopted: a message that arrives while a run is in progress supersedes it, so
  only the latest batch replies — [Chat SDK, «Overlapping messages»](https://chat-sdk.dev/docs/concurrency);
  [clinica-ai #30](https://github.com/nusuqai/clinica-ai/issues/30).
- The cost of only lengthening the debounce: [hermes-agent #44883](https://github.com/NousResearch/hermes-agent/issues/44883)
  («5 s default debounce … adds 5 s latency to every response»).

## Consequences

- A superseded turn's model call is paid and thrown away; it only happens when the patient writes mid-turn.
- The reply arrives a few seconds later in that case: the new turn waits for its own debounce, then runs.
- The welcome sent at the start of a first turn (`_welcome_now`, its own transaction) stays sent; the next turn sees
  it queued and does not repeat it.
- Golden builds `DeskEngine` without the window (off): its turns are driven one at a time.
