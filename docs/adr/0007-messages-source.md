# ADR 0007 — `messages.source`: distinguish the agent's replies from the operator's

**Date:** 2026-08-08 · **Status:** accepted

## Context

The F1 operator panel (Retool against `/admin/*`) shows a conversation's full
history. The agent and an operator both produce outbound WhatsApp texts, but
`messages` only recorded `direction` (`in`/`out`) — an operator reading the
panel could not tell who wrote a given reply. Supervision is the whole point of
the panel (AGENTS.md principle 2: an operator must be able to see exactly what the
agent is doing before deciding to take over), so the distinction is not
cosmetic: it is what makes the "did the agent answer this?" decision possible.

## Decision

Add `messages.source` (`String(16)`, nullable):

- `NULL` for inbound messages — `direction='in'` already says who they are from.
- `"agent"` for outbound messages the agent wrote.
- `"human"` for outbound messages an operator wrote via the panel.

It flows end to end: `handoff.enqueue_reply(..., source=)` puts `source` in the
outbox payload, the outbox worker forwards it to `append_outbound`, and the
`/admin/*` history endpoint exposes it in `MessageOut`. Defaults everywhere are
`"agent"`, and old pending outbox items (which predate operators writing at all)
fall back to `"agent"` via `payload.get("source", "agent")`. The migration
backfills existing `direction='out'` rows as `"agent"`.

## Consequences

- The panel renders three distinct bubbles: patient (inbound), agent (outbound,
  source `agent`), operator (outbound, source `human`).
- No change to the LLM path: `recent_history()` still keys off `direction`, and
  `source` is metadata for humans, not for the model.
- `source` is set at enqueue time, so a human-written message keeps its author
  even if delivery is retried or delayed.
- A future `/admin/*` could also audit *who* (which operator) wrote a message by
  adding an operator id alongside; `source` is the stable author category the
  panel needs today.
