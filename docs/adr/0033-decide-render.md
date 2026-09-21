# ADR 0033 — `decide()` + `DialogueAct` + render (behaviour parity)

**Date:** 2026-09-20 · **Status:** accepted · **Phase 4 of the mostrador redesign**  
**Amends:** ADR 0025 (confirmation copy)  
**Amended by:** ADR 0053 (confirmation also lists the settled insurer)

## Context

ADRs 0030–0032 made every text turn readable and kept the facts. The router
still *spoke* and *chose* in the same place: `InboundService._decide_*_text`
returned a reply body and a state target together, so a change to "what we
ask next" was a change to the sentence, and the other way around. The
mostrador plan's next cut is to separate those: code picks a `DialogueAct`,
templates (or, for small talk only, Haiku) phrase it.

Two product decisions came due with that split:

- The confirmation still listed only the practices (ADR 0025). The approved
  propuesta adds sede and a partial DNI so a patient can catch a wrong
  inference before the write.
- Mid-step questions ("¿voy en ayunas?" during the DNI) were a second model
  call (`classify_deviation`) that `--llm off` could not reproduce. The
  interpreter already labels those turns (`TurnProposal.intent`).

Wizard state names stay. The `requests` table and the collapsed FSM are
Phase 5.

## Decision

**1. Closed act catalog, `app/domain/acts.py`.** `AnswerFaq`, `AskSlot`
(`open` | `confirm_inferred`), `ConfirmList`, `InvitePhoto`, `AckPhoto`,
`Waiting`, `Handoff`, `Refuse`, `Closing`. Extra fields on those types
(an inferred label, an insurer shortlist, `InvitePhoto.retake`, a
`ConfirmList.note`) exist so today's `_decide` can be expressed without a
tenth act. The model never constructs one.

**2. `decide(proposal, form, knowledge, gates) -> PolicyDecision` is the
policy, and it is pure.** Knowledge (coverage rows, tenant sedes, a
preparation quote) and gate *tables* are passed in already fetched.
`run_gates` is itself pure, so a wired reader is fetched once per turn in
inbound and the policy runs the gates. No Sheets, LabWin, or Anthropic call
inside `turn.py`. Wizard targets stay (`ELIGIENDO_SEDE`, `PIDIENDO_DATOS`,
`CONFIRMANDO_ALTA`, …). Failures return a generic `Handoff`.

**3. `render(acts, tenant)` is the only speaker.** Templates, moved out of
`inbound.py`, for confirmation, handoff, photo invite, coverage/prep quotes,
waiting, slot questions. Haiku (`converse`-style, prompt in
`app/prompts/render.py`) phrases only `AnswerFaq(kind="general")`, and the
prompt receives the **act**, not "answer the patient". Coverage conditions
and preparation stay quoted by code (AGENTS.md principle 4).

**4. Confirmation lists practices + sede + DNI last 4.** Copy is rioplatense
and sober:

```
Según la orden, estos son los estudios:
• Glucemia

Sede: Sede Wilde
DNI: ···1222

¿Confirmás que registre estos estudios?
```

Name, doctor stamp and diagnosis stay off the message. This **amends ADR
0025**: the practice list remains, and the two facts the patient can still
correct before the write (sede, document) are shown in partial form. An
unread practice line is still named as unread, never guessed.

**5. Inbound is interpret → capture → decide → render → apply.** Photo ack,
extraction outcome (`_route_extraction`) and LabWin write outcome
(`process_labwin_create`) go through `decide()` for the act; inbound still
owns I/O (vision, `POST /Pacientes`, patient lookup). The `_decide_*_text`
clones are gone. No new `ROUTER_ROUTES` / `VALID_TRANSITIONS` edges.

**6. Mid-step FAQs are read off `TurnProposal.intent`, not a second model
call.** `faq_hours` / `faq_coverage` / `faq_prep` / `out_of_scope` during a
slot become `AnswerFaq` (or `Refuse`) plus the pending `AskSlot`, without
spending an attempt. `classify_deviation` is unused on this path; the
provider method stays.

**7. Replay `DecideBrain`.** `scripts/replay/brain_decide.py` is the Phase 4
adapter: same I/O stubs as Phase 3, `_decide` now running `turn.decide`.
`--fixture --llm off --proposals-cache scripts/replay/fixtures/proposals_reference.json`
is the acceptance run.

## Consequences

- A confirmation the patient sees can catch a wrong inferred sede. That is
  why Phase 2's yes/no existed; this is the other half.
- `--llm off` now answers "¿voy en ayunas?" from the studies sheet (strictest
  fast) instead of burning a DNI attempt. That is an intended behaviour
  change, not a regression: the interpreter already labelled the turn.
- Haiku small talk is one extra call on general-chat turns (interpret +
  phrase). Slot questions, confirmation, handoff, invites stay zero-LLM at
  render time. Latency bound of the plan: at most one interpret + one render
  per text turn.
- `inbound.py` is still the I/O owner and still ~1.6k lines. Phase 5 can
  point `decide()` at `requests` without teaching inbound a new catalog.
- No new dependency, no new env var, no schema migration.

## Alternatives considered

**Keep `_decide_*_text` and only extract the confirmation copy.** Rejected:
the plan's point is one policy function. Leaving the clones would make
Phase 5 rewrite them a second time.

**Haiku phrases every act.** Rejected: confirmation, coverage and handoff
are high-risk; the model does not invent a practice list or a derivation.

**A new FSM state for `ConfirmList`.** Rejected: `CONFIRMANDO_ALTA` already
means that, and Phase 5 deletes the wizard states together.

**Show the full DNI on confirmation.** Rejected by the propuesta: last four
is enough to recognise, not enough to leak a document the patient did not
just type back to them in full.
