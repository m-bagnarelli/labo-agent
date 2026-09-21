# ADR 0016 — The `/reset` dev command: wiping a test conversation from WhatsApp

**Date:** 2026-08-12 · **Status:** accepted  
**Amended by:** ADR 0046 (ack is a thumbs-up, not an enqueued chat bubble)

## Context

Re-running a flow against staging meant deleting rows by hand from the Postgres
instance. `docs/roadmap.md` recorded the practice verbatim — "Staging
test-conversation reset handled by Mariano (destructive)" — an undocumented
manual step that slows the F3 loop, where one pass costs a photo, a coverage
answer, a sede, a DNI and a confirmation.

Mariano's ask (2026-08-12): a `/reset` typed into the same WhatsApp thread that
clears `messages` and `conversations` for the number talking to the agent.

Two constraints shape the design, both discovered while planning:

- **`INICIO` is unreachable from the states a tester gets stuck in.**
  `VALID_TRANSITIONS` (`app/domain/conversation.py`) lets only `CONFIRMADA`,
  `DERIVADO_HUMANO` and `CONTROLADO_POR_HUMANO` reach it. A `_Decision` with
  `target_state=INICIO` would be rejected by `can_transition` and silently
  logged as `inbound.invalid_transition`, sending the reply while leaving the
  FSM untouched. `_Decision.context_updates` is merge-only besides, so it cannot
  empty the context dict either.
- **The command must run before the `HUMAN_STATES` early return.**
  `DERIVADO_HUMANO` is the universal safety net (AGENTS.md principle 3), so it is the
  state testers land in most, and `handle()` returns silently from it before
  `_decide` ever runs. An interceptor inside `_decide`, next to
  `detect_injection`, would be dead code for exactly the case that motivates
  the feature.

Mariano's call on gating (2026-08-12): environment-based only. No phone
allowlist — the Meta dashboard already limits staging recipients.

## Decisions

**1. The command is intercepted in `handle()`, between `inbound.accepted` and
the `HUMAN_STATES` return.** Matched exactly — `text.strip().lower() ==
"/reset"` on a `text` message, never `startswith` or a substring. The check runs
ahead of `detect_injection` (ADR 0008), so an inexact match would let the
trigger ride inside arbitrary text. A reset short-circuits `handle()`: no
`_decide`, no LLM call.

**2. Gated by `environment != "production"`, wired at construction.**
`InboundService` takes a `reset_command_enabled` flag rather than `Settings`,
matching how every other capability is injected (`llm`, `knowledge`,
`extraction`, `gates_reader`, `write_order`). No new environment variable:
`Settings.environment` already exists. When disabled the text falls through to
the normal pipeline — the agent never answers "unauthorized", which would
advertise the command to a patient who typed it by accident.

**3. Children are deleted; the `conversations` row is reset in place.** The
purge order is strict, because no foreign key in this schema declares
`ON DELETE CASCADE`: `outbox` → `labwin_writes` → `orders` → `messages`, then an
update of `conversations` (`state=INICIO`, `context={}`, `sede_id=NULL`,
`state_changed_at` re-stamped). The row survives because the outbox worker's
`_send_text` calls `append_outbound(conversation_id=...)`, which has an FK to
it — deleting the row would break the very confirmation the reset enqueues.
Keeping the id also keeps the operator panel's URL valid. `tenants` and `sedes`
are shared config and are never touched.

**4. `orders` must go whenever `messages` goes.** This is the reason the purge
is wider than the two tables originally named. `messages.wa_message_id` and
`orders.wa_message_id` are two independent UNIQUE keys over the same value.
Deleting messages while keeping orders lets a re-sent photo pass the inbound
dedupe and then receive the **stale** extraction back from
`OrderRepository.create_or_reuse`, which by design never overwrites a stored
extraction (ADR 0011). Deleting orders while keeping messages is the mirror
failure: the dedupe gate swallows the re-sent photo. `labwin_writes` follows
`orders` because of the undeclared cascade.

**5. `outbox` is purged by JSONB payload, across every status.** The queue has
no `conversation_id` column (ADR 0003); all three item types carry it inside
`payload`. A pending `order_extract` or `labwin_create_order` left behind would
fire after the reset and re-drive the FSM. Done and failed rows go too — this is
a purge, not a cancellation. No index backs the predicate; irrelevant for a
manual dev command.

**6. The confirmation is enqueued last**, after the outbox purge, or the DELETE
would remove it in the same transaction.

**7. `_replay_history` now drops leading assistant turns.** The Messages API
requires `messages[0]` to be `role: "user"` and rejects anything else with a
400. After a reset the only surviving row is the outbound confirmation, which
`recent_history` maps to `assistant`, so the next patient message would have
produced `[assistant, user]` → 400 → `LLMError` → `DERIVADO_HUMANO`: the reset
would break the conversation it just cleaned. The fix is not reset-specific —
`recent_history` is a sliding window over the last 20 text messages, so any
long-running conversation can open its window on an assistant turn. This closes
a latent production bug that would have surfaced as an unexplained derivation.

## Consequences

- **Two documented invariants are deliberately bypassed**, which is why the
  feature is environment-gated. `messages` is append-only everywhere else (its
  repository docstring now names the single exception), and the move to `INICIO`
  skips `can_transition` by going through `ConversationRepository.set_state`,
  which persists without validating. Both are stated at the top of
  `app/services/reset.py`.
- **A reset speaks over an operator.** Sitting before the `HUMAN_STATES` return
  also bypasses the `_apply_decision` guard that discards replies when someone
  took control, so `/reset` on a `CONTROLADO_POR_HUMANO` conversation wipes it
  and answers anyway. Correct for a dev tool that is off in production;
  unacceptable if this ever becomes reachable there.
- **Slow items already in flight are not fenced.** An `order_extract` claimed
  and running outside its transaction (ADR 0011) will land in `_apply_decision`
  after the reset and re-transition the conversation. No epoch fence was built
  for this: the remedy is to run `/reset` again. Its outbox row is gone by then,
  and `_apply_decision` already tolerates that (`if item is not None`).
- **Bucket objects are orphaned.** `MediaStorage` has no delete, and media keys
  are *derived* from `wa_message_id` (ADR 0009) — which the reset erases, so the
  objects become unreachable. Accepted: the staging bucket accumulates dead
  objects. Adding `delete_object` was left out of scope.
- **The trigger deletes its own dedupe row**, so a Meta webhook retry re-fires
  the command. Running it twice is idempotent (it resets again and confirms
  again).
- **`state_changed_at` is stamped explicitly** after `set_state`, because
  `set_state` skips no-op transitions to protect the operator wait clock. A
  reset from `INICIO` still needs a fresh clock.
- **`reset_conversation(session, conversation_id)` takes an id, not an
  instance.** At the interception point Tx1 has committed and the caller's
  `Conversation` is detached; with `expire_on_commit=False` its attributes still
  read fine, so assigning to it would have persisted nothing and no-oped in
  silence. It re-reads under the advisory lock, the same shape as
  `_apply_decision`. A consequence worth remembering when verifying: the
  confirmation reply only needs `wa_phone`, which reads fine off a detached
  object, so receiving the reply is **not** evidence the update landed — check
  the panel.
- The purge lives behind a callable service function, so a future
  `POST /admin/conversations/{id}/reset` could reuse it. That endpoint was not
  built: the ask was a WhatsApp command.
