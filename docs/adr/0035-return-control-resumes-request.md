# ADR 0035 — Operator return resumes the request; Jev stays in shadow

**Date:** 2026-09-20 · **Status:** accepted · **Phase 6 of the mostrador redesign**  
**Amends:** ADR 0034 (`return_control` no longer lands on `INICIO` by default)  
**Does not promote:** ADR 0029 (Jev remains shadow-only)

## Context

Phase 5 made the request the durable paper and collapsed the wizard. Taking
the thread still moved `conversations.state` to `CONTROLADO_POR_HUMANO`;
returning it always wrote `INICIO`. The next patient message looked like a
cold start — `decide()` ran `_general_text` — even when the `requests` row
was still `COLLECTING` or `READY` with slots filled. The operator dossier
already showed that paper; the desk ignored it.

The approved plan's last cut is: the panel and the desk agree, and a Jev
agreement report exists so a later ticket can decide whether Jev becomes a
guard. Auto-resume after `DERIVADO_HUMANO` without an operator is still
out of scope (propuesta, 2026-09-19: silence until a human takes over).

## Decision

**1. `handoff.return_control` resumes the open request.** After
`CONTROLADO_POR_HUMANO`, conversation state is:

- `COLLECTING` / `EXTRACTING` / `READY` / `WRITING` when that is the open
  `requests` row (`get_open` — not DONE/NONE/HUMAN)
- `DONE` when there is no open row and the latest request is `DONE` (the
  alta already happened)
- `INICIO` when the paper is missing, `NONE`, or `HUMAN`

The mapping lives in `resume_conversation_state` (`app/domain/request.py`),
pure, so replay can apply the same rule to the in-memory `_request`
snapshot. The next patient turn goes through `decide()` on that status:
`AskSlot` while collecting, `ConfirmList` while ready, `Waiting` while
extracting or writing. No patient-facing message is sent on return itself
— same as today.

`take_control` still only changes conversation state. It does not close the
request. A derive still stamps the request `HUMAN`; returning after that
lands on `INICIO` on purpose. Silence after `DERIVADO_HUMANO` until an
operator takes the thread is unchanged.

**2. Admin UI.** "Devolver el hilo" already called `return-control`. The
backend change is enough for the FSM. The dossier adds a one-word
`abierto` next to an in-flight request status so a taken thread still
reads as an open pedido.

**3. Jev stays in shadow.** `scripts/jev_agreement.py` reads `jev.shadow`
JSON lines (stdin or `--file`) and prints n, agreement vs `turn_intent`,
confusion by label, and confidence buckets. Digits are redacted.
`docs/jev-shadow-report.md` is how to run it against Railway and a blank
"numbers pending live traffic" table. **No percentages are invented.**
Nothing in `decide()` reads Jev. Promotion — guard first: Noul on inviting
a photo after no-order — needs Mariano's explicit go and those numbers.

**4. Replay.** Fixture `conversation_05_return_control.json` inserts
synthetic `take_control` / `return_control` turns (panel actions, not
WhatsApp). `engine.replay_conversation` applies them the same way `/admin`
calls `handoff`, even while a human owns the chat, so return can leave
`CONTROLADO_POR_HUMANO`. The following patient turn must re-issue
`ConfirmList`; `Sí` still enqueues `labwin_create_order`.

## Consequences

- An operator who takes a thread mid-DNI and returns it does not make the
  desk ask for a photo again. Context (`pending_question`, scratchpad,
  slots) was already preserved across take; only the conversation state
  was wrong.
- A derived request (`HUMAN`) is not an open intake. Returning control
  after a derive does not continue the alta. Roadmap 0.5 (out-of-hours /
  retomar without an operator) is still deferred.
- `CONTROLADO_POR_HUMANO` could already transition to any state; this ADR
  uses that edge for the request statuses instead of only `INICIO`.
- Jev log volume is unchanged. The new script is read-only over logs.

## Alternatives considered

**Resume from `conversations.state` saved at take.** Rejected: the paper is
the request. Conversation state during take is always
`CONTROLADO_POR_HUMANO`; the request status is what the desk was doing.

**Auto-resume from `DERIVADO_HUMANO` after N hours.** Rejected: approved
propuesta keeps silence until an operator takes over.

**Promote Jev to a photo-invite guard in this PR.** Rejected: no live
agreement numbers on this VM, and the plan forbids promotion without
Mariano's go.
