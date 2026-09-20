# ADR 0033 — `decide()` + `DialogueAct` + `render()`: policy and copy split

**Date:** 2026-09-20 · **Status:** accepted · **Phase 4 of the mostrador redesign**
**Amends:** ADR 0025 (confirmation copy now includes sede + DNI last 4)

## Context

Phases 0–3 of the mostrador plan (ADR 0029, 0030, 0032, 0031) left the desk
still *deciding and speaking in the same function*. `InboundService._decide`
picked the next wizard state, assembled the WhatsApp sentence, and enqueued
side effects, with a clone of that logic per state (`_decide_coverage_text`,
`_decide_sede_text`, …). The model that wrote FAQ prose was asked to "answer
the patient", which is how a sentence becomes a decision.

The approved plan's Phase 4 is the split: one pure policy function returns a
closed set of acts; a renderer turns those acts into the message; inbound only
gathers knowledge, applies the decision, and talks to LabWin. Wizard state
names stay. The request table, `ALLOWED_ACTS`, and the sin-orden LabWin write
are Phase 5.

## Decision

**1. `app/domain/acts.py`: a closed `DialogueAct` union.** The members are
exactly what today's `_decide` already did: `AnswerFaq`, `AskSlot`
(`open` | `confirm_inferred`), `ConfirmList`, `InvitePhoto`, `AckPhoto`,
`Waiting`, `Handoff`, `Refuse`, `Closing`. No new member unless a current
outcome could not be expressed without it. `Handoff.template` selects the
patient-facing sentence (`None` is the generic derivation); `Handoff.dossier`
is for the operator and is never interpolated into WhatsApp copy. The model
never picks an act — `TurnProposal.proposed_action` is logged elsewhere and
ignored here.

**2. `app/services/turn.py::decide(inp, kn) -> TurnDecision`.** Pure. Knowledge
lookups (coverage sheet, gates, LabWin patient existence, preparation, the
mid-step classifier) are **passed in** on `TurnKnowledge`; inbound is the only
caller that fetches. Output is `{acts[], state_target, effects[]}` plus the
existing `derive`/`reason` pair `_apply_decision` already understands.
`effects` name context merges, `order_extract` / `labwin_create_order` enqueue,
and gate `validated_data` — they are not executed here.

Particular on the **photo path** is still a `Handoff` (`template="particular"`).
That is today's behaviour, not a new "particular → derive" rule: Phase 5 is
what writes LabWin for particular / sin-orden. Encoding the derive as a
universal act would fight that.

An interpreter failure (`proposal is None` while the LLM is wired) is
`Handoff(reason="interpret_failed")`. Plan §3: Phases 1–3 fell back to the
pre-interpret path; Phase 4+ fail closed. `--llm off` still returns a
proposal, so replay is unaffected.

**3. `app/services/render.py::render(acts, tenant) -> str`.** Templates for
everything high-risk or institutional: confirmation, handoff, photo invite,
coverage and preparation quotes, waiting, slot questions. The Spanish
constants moved here from `inbound.py`. Haiku writes the wrapping sentence
**only** for `AnswerFaq` prose and small talk, and the prompt
(`app/prompts/render.py`) is given the **act**, never "answer the patient and
decide what to do". Coverage conditions and preparation notes are still
appended by code, verbatim (AGENTS.md principle 4).

**4. Confirmation lists practices + sede + DNI last 4.** Amends ADR 0025.
Copy is rioplatense, sober: the practice bullets, then `Sede: …` and
`DNI: ···1234`, then the yes/no. Name, doctor stamp and diagnosis are not
fields on `ConfirmList`, so they cannot leak onto the message.

**5. `inbound.py` is interpret → validate/merge → `decide()` → `render()` →
`_apply_decision`.** Photo and outbox outcomes (`_route_extraction`,
`process_labwin_create`, including pipeline/write failures) go through
`decide()` for what the patient hears. The `_decide_*_text` clones,
`_advance_flow`, `_after_dni`, `_confirmation_copy` and `_closing_text` are
deleted. Wizard state names and `ROUTER_ROUTES` are unchanged; no new FSM
edges (ADR 0017 boot gate still holds).

**6. Replay runs this `decide()`.** `scripts/replay/brain_decide.py`'s
`Phase4DecideBrain` is a `TodayDecideBrain` subclass: the wiring (stubs,
forbidden sessionmaker, shadowed order reads) is unchanged, and
`InboundService._decide` now *is* the Phase 4 pipeline, so the CLI
(`--fixture --llm off`) exercises policy rather than a copy of it. Fixture
mode defaults `--proposals-cache` to `scripts/replay/fixtures/proposals_reference.json`
so `--llm off` still carries the authored `TurnProposal` entities Phase 2
needs.

## Consequences

- A change of copy is a template (or a Haiku prompt given an act). A change of
  policy is `decide()`. The two can no longer drift inside one 2k-line method.
- Confirmation replies on the fixtures `different` vs the ADR 0025 shape, on
  purpose: sede and `···1234` were not on the old bubble.
- Hours-then-photo still confirms the inferred sede with a yes/no (ADR 0032);
  it must not ask sede openly. Photo happy path must not gain derives.
- `consulta_general.py` is no longer the patient-facing FAQ prompt. It stays
  in the tree unused this phase rather than deleted (out of scope to tidy).
- No new dependency, no new env var, no schema migration.

## Out of scope (Phase 5 / 6)

`requests` table; collapsing wizard states; `ALLOWED_ACTS`; sin-orden LabWin
write; Jev affecting decisions; operator-return change.

## Alternatives considered

**Keep `_decide` and extract templates only.** Rejected: the clones per state
were already the bug the plan named. Copy and policy would still share a
function the model can be asked to "answer".

**Let Haiku pick the act from `proposed_action`.** Rejected: AGENTS.md
principle 1. The interpreter returns data; code disposes.
