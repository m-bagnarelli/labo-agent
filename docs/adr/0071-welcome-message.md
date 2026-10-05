# ADR 0071 — Code-owned welcome; the assistant says it is an AI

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
