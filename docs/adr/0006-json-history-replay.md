# ADR 0006 — Replay assistant history in the output grammar, not as prose

**Date:** 2026-08-08 · **Status:** accepted

## Context

Reported by Mariano in staging: asking "¿Atienden PAMI?" after a couple of
turns produced an immediate derivation to a human, with no apparent cause.

Investigation (Langfuse trace `a20b358571ce573a58e6e4a98ed09704`): the
generation took 40.8 seconds, `stop_reason: max_tokens`, output `' {'` — the
model emitted a single leading space and then stopped, never completing the
JSON object `output_config.format` required. `LLMReply.model_validate_json`
raised, `_decide_text` caught it and derived to a human, per the F1 exit
criterion (no input leaves a patient without a reply). The safety net worked
correctly; the underlying generation still shouldn't fail.

The conversation history at that point had `assistant` turns stored as plain
WhatsApp-formatted prose (`"Tenemos 3 sedes:\n\n🏥 Sede Centro: ..."`), while
the current turn's `output_config` forced the model into strict JSON-object
decoding. The model was being asked to continue a conversation where its own
prior turns look like free text, under a grammar that only allows JSON
starting from token one — a mismatch between the shape of the context and the
shape being enforced now.

**Reproduction.** The exact failing input (system + 5-turn history) was
replayed 20 times against the live API:

| History shape | Result |
|---|---|
| Assistant turns as stored prose (as shipped) | **19/20 ok, 1 failure** — `stop_reason=max_tokens`, output `' {'`, identical to the staging failure |
| Assistant turns reshaped as JSON matching `output_config.format` | **20/20 ok** |

~5% is not noise from a single run; it is a rate tied to the request shape.
The reshape alone eliminated it in the repro sample.

## Decision

`LLMProvider._replay_history()` reshapes every stored `assistant` turn into
JSON matching `LLMReply`'s schema (`{"intent": "consulta_general",
"insurer_mention": null, "reply_text": "<content>"}`) before sending it to the
API — regardless of what was actually sent to the patient (which may include
appended verbatim coverage text; see `app/services/inbound.py`). `user` turns
are unchanged. Content over `MAX_REPLAYED_ASSISTANT_CHARS` (400) is truncated:
this also avoids replaying long curated coverage blocks back as if they were
the model's own natural phrasing, a secondary risk independent of this bug.

Two more changes ship alongside, hardening the same code path rather than
just patching the trigger:

- **Explicit client timeout** (`llm_timeout_seconds`, default 25s). The SDK's
  10-minute default let the degenerate call run 40s with no ceiling — fine
  for a batch job, not for a WhatsApp reply.
- **One retry on unparsable output** (`max_attempts`, default 2). The call is
  read-only with no side effects, and runs before Tx2, so retrying is safe.
  Retry is scoped to *this* failure mode only — connection/rate-limit/5xx
  errors still raise immediately and rely on the SDK's own retry policy
  (`max_retries`), not this loop.
- Switched from `client.messages.parse()` to `client.messages.create()` +
  manual `model_validate_json`, so a failed attempt still has the raw text,
  `stop_reason` and token usage to log and to attach to the Langfuse
  generation (`parse()` raised before any of that was reachable).

## Consequences

- Coherent multi-turn conversations (the point of replaying history at all)
  keep working — the model still sees what it said, just in the grammar it's
  now required to emit, not the shape it emitted it in originally.
- A conversation with many long assistant turns costs a few more prompt
  tokens per turn from the JSON envelope; negligible next to the reply text
  itself, and the 400-char cap bounds the worst case.
- If `output_config.format` ever changes shape, `_replay_history` must change
  with it — the reshape target is that schema, not an independent contract.
- Known residual risk, not addressed here: replaying a coverage answer's
  appended verbatim conditions back as part of `reply_text` teaches the model
  by example that it can state conditions directly, in tension with "the LLM
  never rewrites curated content" (AGENTS.md principle 4). The service still composes
  the final message itself every turn, so this is a style/drift risk on longer
  conversations, not a correctness bug. Left as a follow-up: either strip the
  appended block before storage or track `reply_text` separately for replay.
