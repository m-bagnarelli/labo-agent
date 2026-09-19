# ADR 0029 — Order-negation veto, prompt fix, and Jev in shadow mode

**Date:** 2026-09-19 · **Status:** accepted

## Context

A real conversation exposed the bug that started the mostrador redesign: a
patient wrote "no tengo orden, es para un ADN". `detect_order_intent` matched
`"tengo orden"` — a plain substring of `"no tengo orden"` — and the flow
invited a photo of an order the patient had just said did not exist. It asked
twice more, then derived without ever recording that the study was an ADN
test or that the patient was paying out of pocket. The root cause is narrow (a
phrase list with no negation check); the underlying gap is wider — "sin orden"
does not exist as a path yet, and the general-chat prompt itself assumed
"quiere hacerse un estudio" implied "tiene una orden".

The approved plan (`propuesta-mostrador-final.md`, shared with Mariano)
schedules the full sin-orden intake — a request-status FSM, a scratchpad, and
writing LabWin without a photo — for later increments (1–2), gated on a replay
harness (1.5) that has not run yet. Increment 0 is deliberately the smallest
slice that stops the immediate harm: never invite a photo from a patient who
said they have no order, and never let the model keep assuming otherwise.

Separately, Mariano has access to TypeSafe's Jev (a "System One" classifier:
typed questions in, calibrated probabilities out, no text generation — see
`docs/typesafe-jev.md`). The plan calls for introducing it in shadow mode
first — classify every turn, log it, change nothing — before deciding whether
it becomes a guardrail or a primary classifier later.

## Decision

**1. Negation veto (`app/services/order_intent.py`).** `detect_order_negation`
checks a small, curated phrase list ("no tengo orden", "sin orden", "no me
dieron orden", "por mi cuenta", "x mi cuenta", and their close variants) before
`detect_order_intent` checks `_ORDER_PHRASES`. A negation match always wins,
even though "no tengo orden" would otherwise satisfy "tengo orden". Kept
conservative on purpose — the real staging conversations are still the
negative test fixtures for this file, and a false positive here would hijack a
turn that had nothing to do with an order.

**2. `app/services/inbound.py` checks the veto explicitly**, not only through
`detect_order_intent`'s internal guard: `ORDER_INVITE_REPLY` is never sent when
`detect_order_negation` matches, independent of how that helper's internals
evolve. A negated message falls through to the same Haiku turn a patient who
never mentioned an order takes — no new branch, no new state.

**3. The general-chat prompt stops assuming "quiere estudios" implies "tiene
orden"** (`app/prompts/consulta_general.py`). Three cases, each one sentence:
a patient who says they have an order is invited to send the photo (unchanged);
a patient who wants a study but did not say whether they have an order is
asked, in one short sentence, whether they have it or it's "por su cuenta"; a
patient who says they do **not** have an order is never asked for a photo —
`intent=pedir_humano`, and the model closes with the existing handoff tone
(`DERIVATION_REPLY`, unchanged). This increment does **not** capture "es un
ADN, particular" into a request record — that is increment 1's scratchpad. The
handoff at least now knows a lab operator is looking at a "no order" case
instead of a silent multi-turn dead end.

**4. Jev shadow (`app/providers/typesafe.py`, wired in `app/main.py` /
`app/services/inbound.py`).** Every inbound **text** turn that reaches
`_decide` (i.e. not in `HUMAN_STATES`, not `/reset`) is classified in the
background against a closed Choice catalog — `faq_hours`, `faq_coverage`,
`faq_prep`, `order_photo`, `estudio_sin_orden`, `fill_slot`, `confirm`,
`human`, `out_of_scope`, `other` — plus one Noul, "the patient states they
have no medical order". The call:

- Sends **only** the message text (digit runs redacted to `[num]`), a coarse
  state name (`ConversationState.value`), and the pending slot name when one
  exists. Never photo bytes, the extraction JSON, `validated_data`, or a raw
  DNI (`docs/typesafe-jev.md` §Risks).
- Is direct HTTP against `POST https://api.typesafe.ai/v1/systemone` — no
  `typesafe-sdk` dependency added this increment, and never
  `langchain_typesafe` (AGENTS.md: no LangChain/LangGraph anywhere).
- Runs as a fire-and-forget `asyncio.create_task`, scheduled *after* `_decide`
  returns and *before* Tx2, so the reply is never delayed by it. A ~2s client
  timeout bounds the call; any failure (timeout, non-2xx, malformed body) is
  swallowed inside `TypeSafeProvider` and logged once — it can never raise
  into the reply path.
- Logs one `jev.shadow` structlog event per turn: Jev's choice, its full
  probability distribution, its confidence, the "no order" probability, the
  conversation's state, the pending slot, and `code_path` — a label for what
  the code actually did (`order_invite`, `haiku_converse`, `derive`,
  `coverage_answer`, …), computed *after* the decision so it can never affect
  it. Also opened as a Langfuse span (`jev-shadow`) when Langfuse is
  configured, mirroring `LLMProvider`'s existing tracing shape.
- **Zero effect on the reply or the FSM.** Nothing in `_decide` or
  `_apply_decision` reads the Jev result. This is the whole point: measure
  agreement between Jev's label and the code path before trusting it with
  anything (per the plan's §5, phase 1 — "primera semana, en sombra").

**Config:** `TYPESAFE_API_KEY` (required to enable; empty disables the shadow
call outright), `TYPESAFE_BASE_URL` (optional, defaults to
`https://api.typesafe.ai`), `JEV_SHADOW_ENABLED` (optional, defaults to true
once the key is set — lets staging turn it off without unsetting the key).
Logged once at boot (`startup.jev_shadow_enabled`) alongside the other
provider-configured flags.

## Consequences

- The negation veto and the prompt fix are the whole user-visible change:
  a patient who says they have no order is never asked for a photo again.
  They are *not yet* routed through a dedicated sin-orden intake — that
  patient still ends in `DERIVADO_HUMANO` today, just without the two extra
  useless "mandame la foto" turns first, and with the model's own reply
  acknowledging what they said.
- `app/services/inbound.py` gained a small amount of state (`self._jev`,
  `self._jev_tasks`) and one new fire-and-forget code path. No new
  `ConversationState`, no new `ROUTER_ROUTES` edge, no schema change.
- `jev.shadow` volume is roughly one line per patient text message once the
  key is set. It is a read-only observability signal; nothing downstream
  consumes it yet besides log/Langfuse inspection.
- Choosing direct HTTP over `typesafe-sdk` avoids a new runtime dependency for
  a shadow-only call built on `httpx`, which the project already depends on.
  Revisit if Jev moves to guard or primary-classifier duty (the plan's later
  phases) and the SDK's retry/typing conveniences start to matter.
- No automated tests were written or run for this increment (project rule,
  2026-08-22: tests are coordinated with Mariano and deferred). Verified
  manually: the exact reported phrase ("no tengo orden, es para un ADN") no
  longer matches `detect_order_intent`; a positive order announcement
  ("tengo la orden médica") still short-circuits before the LLM is called;
  `TypeSafeProvider.classify_turn` swallows a timeout and a malformed response
  and returns `None` in both cases; an end-to-end `InboundService.handle()`
  run against a local Postgres showed the negation case landing in
  `DERIVADO_HUMANO` with the standard handoff reply, `ORDER_INVITE_REPLY`
  never sent, and one `jev.shadow` log line with `code_path=derive` next to
  Jev's own `estudio_sin_orden` / `no_order=0.95` classification.

## Out of scope (later increments, per the approved plan)

- The sin-orden scratchpad, request-status FSM, and writing LabWin without a
  photo (increment 1–2).
- The replay harness (increment 1.5), required before increment 2.
- Jev as a guardrail or primary classifier — this increment only measures
  agreement.
- Any confirmation-copy change, admin UI change, or request-status FSM work.
