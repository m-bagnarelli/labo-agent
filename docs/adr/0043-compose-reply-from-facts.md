# ADR 0043 — Compose the WhatsApp reply from a code-owned facts packet

**Date:** 2026-09-20 · **Status:** accepted  
**Amended by:** ADR 0044 (no mid-thread re-greet; `cite_verbatim` is a flag), ADR 0052 (sede ask sheet), ADR 0096 (particular prices from the laboratory's list)  
**Amends:** ADR 0033 (`render()` owns wording; Haiku phrases only `AnswerFaq` small talk)  
**Does not promote:** Jev remains shadow-only. FSM table, LabWin writes, and gates are unchanged.

## Context

`render()` held the patient-facing Spanish: coverage yes/no, hours copy, slot
asks, confirmation, handoff, photo invite. Code decided the act, then a
template answered a *different* question than the one the patient asked.
Live: “valor particular” with OSDE + coagulograma became
`Sí, OSDE cubre el estudio de coagulograma.` because the coverage FAQ
template ignored `particular_asked` and we had no price.

ADR 0033 rejected “Haiku phrases every act” because confirmation, coverage
and handoff were high-risk if the model invented a practice list or a
derivation. That risk is the *facts*, not the wording. Code already knows
the facts.

## Decision

**1. `decide()` emits a typed `ReplyBrief`.** Machine ids and resolved
values: `act`, insurer, practice, coverage verdict, `particular_asked`,
`particular_price` (null until we have a price), sede, hours rows, slot
fields, confirm list, handoff/refuse kinds, `must_not_claim`,
`cite_verbatim`. No Spanish sentences. Prices and Nomen matches are never
invented here.

**2. `compose_reply` (Haiku, same family as `interpret_turn`) writes the
WhatsApp text from that brief plus this patient message.** Rioplatense desk
voseo; no “asistente”/“bot”. It does not pick FSM transitions and does not
call LabWin. If they asked particular and `particular_price` is null: no
number; mostrador. If compose throws or returns empty → `DERIVADO_HUMANO`,
never silence.

**3. `render()` stops owning wording.** It calls compose and **appends**
inherited strings (`conditions_text`, weekday/hours windows, preparation,
a conditioned excerpt). It does not keep a parallel template path.

**4. Injection refusal stays code-owned** (`SECURITY_REPLY` in
`security.py`, applied in inbound). That is ADR 0008, not desk copy.

**5. Persist compose prompt + completion in `turn_debug.haiku.render`
(`call=compose_reply`).** The operator dossier shows it as a third call
next to interpret and Jev (still shadow).

## Consequences

- Coverage + particular no longer answers a price question with “Sí, X cubre…”.
- Every text turn is interpret + compose (two Haiku calls), same bound ADR
  0033 already accepted for small talk.
- `--llm off` / missing model derives instead of falling back to templates.
- Replay slot-reask counters match on “dni”/“sede” in the composed line.

## Alternatives considered

**Coverage FAQ only, leave hours/slots templated.** Rejected by the
approved all-templates cut: the same class of bug lives in every template.

**Keep templates as fallback when compose fails.** Rejected: a parallel
path would keep answering the wrong question.

**Promote Jev to pick the act.** Rejected: out of scope; Jev stays shadow.
