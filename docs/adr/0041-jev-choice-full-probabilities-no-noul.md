# ADR 0041 — Jev Choice: full probabilities, cobertura in the payload, Noul dropped

**Date:** 2026-09-20 · **Status:** accepted  
**Amends:** ADR 0029 (Noul “no order”), ADR 0038 (Noul is not how we ask no-order), ADR 0039 (dossier JSON crudo)  
**Does not promote:** Jev remains shadow-only

## Context

After PR #40 the operator drawer showed JSON crudo like:

```json
{
  "choice": "other",
  "probabilities": { "other": 0.55 },
  "confidence": 0.55,
  "no_order": null
}
```

TypeSafe Choice returns a probability for every listed option; those floats sum to ~1. `confidence` is a separate peakedness statistic, not the winner’s share. The dossier was reconstructing `{winner: confidence}` when the stored map was empty or unparsed, then painting that onto the table (Other 55%, everyone else 0%).

Separately, “Atienden por swiss medical?” won `other`. `cobertura_request` already existed as a Choice id (never `coverage_request`), but the option text was thin, and the drawer listed Cobertura Request from a hardcoded catalog — that 0% did not prove Jev was asked the option.

Noul `no_order` duplicated the code slot `has_order=false` (“no tengo orden”).

## Decision

**1. Persist the actual Choice answer.** `TypeSafeProvider` keeps every key in `answers.intent.probabilities` as real floats. `jev_payload` stores `{choice, probabilities, confidence}` — no `{winner: confidence}` and no `no_order` field. The dossier JSON crudo is that stored payload. The admin router must not rebuild a one-key map from `confidence`.

**2. `cobertura_request` is in the TypeSafe payload.** Same id. The criterion and the Choice instructions include atienden / trabajan con / se puede ir por / aceptan plus an example (“Atienden por Swiss Medical?”). `other` is leftover greeting/chitchat, not coverage. Drawer rows are the option ids from the stored prompt’s `criteria` (union extra probability keys); each % is `probabilities[option]`, or 0 only for a missing key.

**3. Drop the Noul.** The shadow call is Choice only. `has_order=false` stays a code slot. No new Choice id for no-order. The drawer does not show “sin orden” from Jev.

**4. Jev stays in shadow.** Nothing in `decide()` reads the result.

## Consequences

- Turns stored before this ADR may still have a one-key `probabilities` object; the UI will not invent the rest of the mass.
- New shadow calls no longer log `jev_no_order`. Agreement remains Choice vs Haiku `turn_intent`.
- Promotion of Jev is still a later decision.
