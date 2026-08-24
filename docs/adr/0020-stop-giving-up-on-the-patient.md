# ADR 0020 — Stop giving up on the patient

**Date:** 2026-08-22 · **Status:** accepted

## Context

The flow map made one number impossible to ignore: **24 of 47** decision leaves
ended in `DERIVADO_HUMANO`. Reading them with Mariano, about ten were correct —
LabWin down, Sheets down, the model failed, an insurer that is not in the
sheet, a critical gate finding. The rest were the flow giving up on a patient
who was behaving reasonably.

Five cases, four of them confirmed live on staging:

1. **Asking a question mid-step cost an attempt.** "¿Voy en ayunas?" while the
   flow wanted a DNI parsed as a bad DNI. Two reasonable questions and the
   conversation derived without either being answered.
2. **`MAX_ATTEMPTS = 2` meant two *total* failures** — one mistake, one re-ask,
   out. Fewer chances than any human would give.
3. **The coverage shortlist derived on the first miss.** No counter at all, and
   it is the one place where the patient is choosing from a list *we* wrote.
4. **"No" to the confirmation derived**, when a patient who declines is almost
   always trying to fix something.
5. **An off-topic question derived.** "¿Cuántos grados hace?" reached
   `DERIVADO_HUMANO`, and from there the patient's next message — "¿Qué obras
   sociales atienden?", exactly what this agent exists to answer — was met with
   silence. One question about the weather locked them out.

## Decisions

**1. Retry budgets are per step.** `MAX_ATTEMPTS` is a dict: three for obra
social, sede, DNI, confirmation and correction; **two for the photo**, since a
third unreadable photo rarely reads better and each retry costs a vision call
and asks the patient to shoot again.

**2. The shortlist gets the same budget, and a matcher of its own.**
`services/coverage.py:match_candidate` is separate from `match_insurer` because
it is a separate problem: matching a name read off a photo against the whole
sheet is not interpreting a person's pick from three lines on their screen.
People answer with the part that differs ("210"), with filler ("la 210"), or by
position ("la primera"). Name rules run **before** position, so when a plan is
called "OSDE 2", answering "2" means that plan and not the second row.

**3. "No" leads to a correction, not to a person.** `CONFIRMANDO_ALTA` →
`CORRIGIENDO_DATOS`, which offers the two fields the patient gave us. The named
field is cleared and `_advance_flow` is left to notice it is missing, so the
correction re-enters the same chain everyone walks and climbs back to the
confirmation on its own. **Obra social is deliberately not on offer**
(Mariano, 2026-08-22): changing it re-runs the coverage match and the gates, so
the order could still derive after we made the patient choose.

**4. Mid-step, the model classifies and the code routes.** When a step's parser
fails, `_answer_deviation` asks the model whether the message was a question.
If it was, the model's answer goes out followed by the pending question
**verbatim, appended by code** — the model never rewrites what we are asking.
No attempt is spent.

**5. Off topic is not a reason to fetch a person, in either path.**
`LLMReply.intent` gains `fuera_de_alcance` and `DeviationReply.kind` gains the
same: decline in a sentence, say what the agent can help with, stay put.
`pedir_humano` is now reserved for a patient who asks for a person, is upset,
or has a laboratory matter the agent cannot resolve. Medical advice and result
interpretation are `fuera_de_alcance` too — still refused, but pointing at the
patient's doctor rather than at a clerk who also cannot answer.

The prompt is told *why*: "derivar tiene un costo real: la conversación queda en
manos de una persona y el agente deja de responder". That consequence was
invisible to the model, and it is the whole reason the mistake was expensive.

**6. Every failure path in `_answer_deviation` returns `None`**, which is the
behaviour that existed before it: no LLM, no tenant, unparsable output, over
the ceiling, any exception — the attempt is counted and the question re-asked.
The branch can only add answers. Deriving from there would make asking a
question *worse* than before the feature existed.

**7. `MAX_DEVIATIONS = 3` per step.** Both `pregunta` and `fuera_de_alcance`
draw from it. Without a ceiling, text the classifier keeps calling a question
would loop forever: every turn answers and re-asks, no attempt is ever spent,
and nothing ends the conversation.

## Consequences

- Derivations went from 24/47 to 24/53 — a smaller share, but the honest
  reading is that three paths that ended in a person now continue, while the
  new branches added leaves of their own.
- **`DERIVADO_HUMANO` remains a one-way door**, and that is what made case 5
  expensive rather than merely wasteful: everything the patient writes
  afterwards is `inbound.silenced`. With an operator watching the panel that is
  correct; with nobody watching, the patient is mute forever. Roadmap **T6/D3**
  ("whoever takes control finishes it") and **T7** (a watchdog over
  `state_changed_at`) are the fixes, and this ADR raises their priority.
- The classifier adds one Haiku call per unparseable mid-step message. Bounded
  by `MAX_DEVIATIONS`.
- Not aligned, and known: `detect_injection` still runs ahead of state routing
  (audit **B12**), so a DNI answer that trips an injection pattern gets the
  fixed refusal with no attempt and no re-ask.
