# ADR 0039 — Persist Haiku/Jev prompts on the turn, not Langfuse

**Date:** 2026-09-20 · **Status:** accepted

## Context

Mariano debugs LAB DEMO from the operator console while a WhatsApp turn
is in flight. Haiku (`interpret_turn`, and `converse` when small talk is
phrased) and Jev (shadow classifier) already send prompt/response to
Langfuse. The dossier cannot query Langfuse, and staging after a real
turn had nothing to show.

`messages` is append-only: Jev is fire-and-forget *after* Tx1 commits
the inbound row, so the prompt cannot live on that row.

ADR 0038 is the Jev Choice catalog (message kind) on PR #35. This
decision is the operator read surface, not that catalog.

## Decision

**1. Postgres table `turn_debug`.** One row per inbound text message:
redacted patient excerpt, Haiku payload, Jev payload. Inserted as soon
as the interpreter returns (Jev `pending` or `disabled`); patched when
`converse` runs and when the shadow call finishes (`ok` / `timeout` /
`error`). `/reset` deletes these rows before `messages` (FK).

**2. The dossier reads it.** `GET /admin/conversations/{id}` includes
`llm_turns` (newest first, last 30). Cookie auth unchanged. Digit runs in
`patient_text` are redacted with `redact_digit_runs` (`[num]`). Jev/Haiku
JSON is stored as numbers and labels — scores are never walked through the
digit redactor. Bearer tokens never stored.

**3. Langfuse stays.** This is an operator read surface, not a
replacement for traces. Jev stays in shadow: the panel must not look
like Haiku failed when Jev timed out or has not logged yet.

Rejected: stuffing the payloads into `conversations.context` (that JSON
is the scratchpad) or updating `messages` (append-only invariant).

## Consequences

- Staging shows Haiku and Jev in the open conversation's expediente after
  a WhatsApp text turn, without opening Langfuse.
- A missing Jev key yields `jev.status=disabled`, not an empty Haiku
  block.
- Promotion of Jev out of shadow is unchanged.
