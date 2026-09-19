# ADR 0030 — `TurnProposal`: one structured read of every patient text turn

**Date:** 2026-09-19 · **Status:** accepted · **Phase 1 of the mostrador redesign**

## Context

The mostrador plan Mariano approved on 2026-09-19 replaces the wizard with a
turn pipeline: *interpret → validate → merge → decide → render → apply*. This
ADR is its first step, and only its first step.

Today the router reads a patient text turn through a scatter of small
deterministic extractors — `detect_order_intent`, `detect_order_negation`
(ADR 0029), `_extract_dni`, `_match_sede`, `_is_particular_reply`,
`match_insurer` — each of which only runs in the one state that asks the
question it answers. A patient who says their sede while we are asking for the
DNI is not heard. A patient who says "no tengo orden" in words the phrase list
does not carry is invited to photograph an order they do not have. The list of
phrases grows with every real conversation, which is the treadmill the
redesign exists to get off.

Jev (ADR 0029) reads every turn already, but as a *label only*: no entities,
early access, one confidence number, and no track record on rioplatense
traffic. It cannot be the interpreter, and it is not the point of this ADR.

## Decision

**1. One model call per patient text turn returns a `TurnProposal`.**
`app/domain/turn.py` defines it: `intent` (the closed `TurnIntent` catalog —
the same one Jev answers with), `entities` (`TurnEntities`: practices,
sede_mention, dni_candidate, insurer_mention, has_order, particular,
correction) and `proposed_action` (`ProposedAction`). `interpret_turn` in
`app/providers/llm.py` makes the call against Haiku (`llm_model`) with
structured output, and `app/prompts/turn.py` is its prompt.

The interpreter returns **data**. It never writes a sentence a patient will
read: `converse` and the fixed templates still own every word that goes out.
The worst a bad interpretation can do is route a turn wrong — never invent a
coverage condition, a price or a preparation.

**2. The proposal is logged everywhere and acted on in one place.** Every
successful read emits `turn.proposal` (intent, proposed action, entities,
`state`), which is what this phase is really for: a record of how the
interpreter reads real staging traffic, before any behaviour is built on it.
The single branch that consults it is the sin-orden one — `_says_no_order`
takes `entities.has_order is False` **or** `detect_order_negation`, so the
phrase list still stands alone when the interpreter is unavailable. Everything
else — coverage, sede, DNI, confirmation, correction, the photo path — routes
exactly as it did before.

**3. The sin-orden branch derives, deterministically, in the router.**
ADR 0029 vetoed the photo invite and left the derivation to the
`consulta_general` prompt returning `pedir_humano`. The router now owns both:
one `_Decision` with `ORDER_SIN_ORDEN_REPLY` and `derive=True`, in `INICIO`,
`CONSULTA_GENERAL` and `ESPERANDO_ORDEN`. Two things improve. The patient gets
the same answer whether or not the prompt cooperates, and the turn costs one
model call instead of two. The sin-orden path that collects practices and
*writes LabWin* — what Mariano approved as the end state — is a later phase;
until then this is a handoff with what the patient already said.

**4. Nothing is read in a state where the reply is already fixed, and never
on an injection attempt.** `_maybe_interpret_turn` skips non-text messages,
`IN_FLIGHT_STATES` (`EXTRAYENDO`, `CARGANDO_LABWIN` — their reply is a fixed
acknowledgement whatever the patient writes) and anything `detect_injection`
flags, because ADR 0008 promises those never reach a model at all.

**5. Digit runs are masked in `turn.proposal`.** `TurnProposal.masked_fields()`
replaces every digit run with `[digitos]`, so a DNI, a phone number or an
affiliate number cannot reach the logs through the one field designed to carry
it (`dni_candidate`). Same rule, different boundary, as the redaction
`TypeSafeProvider` already applies before text leaves for TypeSafe.

**6. Jev stays in shadow and now reports agreement.** `jev.shadow` carries two
new fields: `turn_intent` (the interpreter's label) and `agrees`. `agrees` is
null when there was no interpretation to compare against — no key, an
in-flight state, an injection, a failed call — which is itself worth counting.
Nothing about Jev's answer reaches a branch. Whether Jev is ever promoted out
of shadow is a later decision, and this log line is the evidence it will be
made on — read with the caveat TypeSafe's own guidance states
(`.agents/skills/typesafe-ai/SKILL.md`): a Choice confidence measures how
concentrated the distribution is, not whether the answer is right, so
agreement rates are the signal here and `jev_confidence` is not a proxy for
correctness.

**7. Fail closed onto the path that ran before.** `interpret_turn` raising,
the tenant config missing, or no LLM wired all return `None` from
`_interpret_turn` (logged as `turn.interpret_failed`), and every branch below
works with `proposal=None`. Reading a turn must never become a new way to
fail a patient (AGENTS.md principle 3).

## Consequences

- A text turn in a wizard state now costs one interpreter call whose result
  nothing reads yet. That is deliberate: the log is the deliverable, and the
  next phase consumes those same entities. Worst case for a turn that also
  deviates is two Haiku calls (interpret + `classify_deviation`), which the
  plan's one-interpret-one-render budget absorbs from the phase after next.
- `converse` and `classify_deviation` stay exactly as they are. Nothing is
  deleted this phase.
- `history` reaches the interpreter as a transcript inside the single user
  message, not as replayed `assistant` turns. Replaying prose under a grammar
  the assistant never emitted is what produced the whitespace loop of
  ADR 0006, and `TurnProposal` is a shape no prior turn was ever written in.
- `TurnProposal`'s three top-level fields carry no `Field(...)` metadata: a
  description or default next to a `$ref` makes Pydantic emit `allOf`, which
  Anthropic rejects. ADR 0026 sanitises the constraint keywords; this is the
  same lesson one keyword family over, and the meaning lives in the prompt.
- `ORDER_SIN_ORDEN_REPLY` is a new patient-facing string in `inbound.py`. The
  plan moves all of them to `render.py` two phases from now; it is written to
  be moved, not to stay.
- No new dependency, no new env var, no schema change, no FSM change. The
  ADR 0017 boot gate passes untouched — the sin-orden branch derives, and a
  derivation declares no transition.

## Alternatives considered

**Let the sin-orden derivation stay with the prompt (ADR 0029's shape) and use
`has_order` only to veto the photo invite.** Rejected, but narrowly: it is the
gentler failure mode, since a false `has_order=False` would then cost the
patient one clarifying question instead of a silent handoff they cannot
recover from. It loses on determinism — "derive" would depend on Haiku
returning `pedir_humano` on a turn whose whole point is that the flow
misreads it — and on the plan, which asks for the branch to be code's. If
staging shows the interpreter calling no-order where a patient has one,
flipping this back is a three-line change.

**Route on `proposed_action` this phase.** Rejected: that is `decide()`, two
phases away, and it would put the model back in charge of transitions —
exactly the inversion AGENTS.md principle 1 forbids. The field is collected
and logged so the later policy can be written against real proposals instead
of guesses.

**Promote Jev to the interpreter.** Rejected: Jev returns a label, not
entities, and the pipeline needs entities. Shadow first, with numbers.
