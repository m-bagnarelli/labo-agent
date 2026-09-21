# ADR 0046 — `/reset` acks with a thumbs-up, not a chat bubble

**Date:** 2026-09-21 · **Status:** accepted  
**Amends:** ADR 0016 (dev `/reset` wipe)  
**Does not change:** Purge order, production gate, FSM bypass.

## Context

ADR 0016 enqueued a confirmation text after the wipe: «Listo, borré el
contexto…». That bubble became the first history row of the “fresh” thread, so
the next patient line was not a true first touch. Testers also had to ignore
the agent’s own ack before starting the scenario.

## Decision

After the wipe transaction commits, the agent **does not send text**. If
WhatsApp is wired, it reacts 👍 on the inbound `/reset` `wamid` (Cloud API
`type: reaction`). A failed reaction is logged; the conversation is already
clean. No `messages` row and no outbox item.

## Consequences

- Next inbound is `first_touch` with empty history.
- The `conversations` row still survives (panel URL, outbox FKs).
- A Meta retry of `/reset` still re-wipes; it may add another 👍 on the same
  message.
