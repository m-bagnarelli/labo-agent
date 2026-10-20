# ADR 0072 — Code-owned welcome; the assistant says it is an AI

**Date:** 2026-10-05 · **Status:** accepted · **Roadmap:** Open gaps — «Welcome message»  
**Supersedes:** ADR 0044's locked first-touch line («Hola, gracias por comunicarte con {lab}.» / «¿En qué te ayudamos?»), and the «never say you are an assistant, a bot or an AI» rule (ADR 0043, carried into the ADR 0061 prompt)  
**Does not change:** no re-greeting after the first turn (`first_touch`), no welcome on a first turn that hands off, the rest of the copy rules (no emojis or enthusiastic exclamations in what the model writes)

## Context

Mariano asked for a longer welcome that introduces the assistant by name as
an AI, offers the order pre-registration and says a person from
Administración is one message away. The old line lived in two places: the
prompt (when the model wrote freely) and `templates.greeting()`, prefixed by
the engine to the photo ack and terminal templates.

## Decision

1. The welcome is fixed text in `templates.py` (`welcome_intro`,
   `WELCOME_QUESTION`, `welcome`). The model never greets.
2. On the first turn (`_first_touch`) that does not hand off, the engine
   applies it in one place after the outcome is computed:
   - the patient only greeted → the prompt tells the model to answer exactly
     `WELCOME_QUESTION`; the engine swaps that (compared without emoji or
     punctuation) for the whole welcome, one bubble;
   - anything else (a request, a photo, unsupported media) → the intro goes
     as its own bubble (`_Outcome.welcome`), then the normal reply. The
     outbox keeps per-conversation order.
   If the model strays from the exact question, the patient gets the intro
   plus the model's line: two bubbles, never a missing welcome.
3. The assistant's name is per tenant: `assistant_name` in the tenants JSON
   (`Tenant.assistant` falls back to the lab name). Config-only, no column:
   the engine reads the config `Tenant`.
4. The prompt drops the ban on saying it is an AI: if asked, it is the
   laboratory's virtual assistant with AI. Golden `NEVER` no longer lists
   «asistente virtual» / «inteligencia artificial».

## Consequences

- First replies are two WhatsApp bubbles when the patient opens with a
  request. Golden `greeting_only` expects exactly one bubble. The golden harness leaves
  the intro bubble out of `reply_contains` / `reply_excludes` and checks the
  first bubble starts «👋 ¡Hola! Soy LabDemo».
- A second laboratory sets its own `assistant_name`; the rest of the welcome
  text is shared until a lab asks for different copy.

## Amendment (2026-10-06): the welcome does not wait for the model

On staging the first reply took 7–15 s because the welcome went out with the
model's answer. Now, on the first touch:

- A message that only greets («hola», «buen día, ¿cómo estás?»: every word a
  greeting, `_only_greets`) gets the whole welcome with no model call.
- Anything else in text: the intro is queued at the start of the turn
  (`_welcome_now`, own transaction, no version bump) and sends while the
  model runs; the reply follows. Sends and turns queue separately per
  conversation, so the intro is not held behind the turn. A retried turn sees
  the queued reply (`_Snapshot.queued_reply`) and does not welcome again.
- Consequence: a first text turn that hands off now gets the intro before
  the handoff notice (it is sent before the outcome is known). A greeting the
  detector misses («qué tal») gets the intro, then the model's «¿En qué puedo
  ayudarte?» as a second bubble.
- Photos are unchanged (that path is code, already fast).

### Amendment 2026-10-20 — a laboratory without an assistant name

The first real laboratory has not chosen a name for its assistant (Mariano). Without `assistant_name` the welcome no
longer falls back to «Soy <laboratory name>, el asistente…»; it opens «👋 ¡Hola! Soy el asistente virtual con
Inteligencia Artificial del <laboratory name>.», with `name` written as the patient should read it («Laboratorio
Dra. Laura Lorenzatti»). The rest of the welcome is unchanged, and a laboratory with a name (`labdemo`) keeps
«Soy LabDemo, el asistente virtual con Inteligencia Artificial del Laboratorio.».
