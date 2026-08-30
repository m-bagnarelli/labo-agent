# ADR 0024 — A photo is a read when it has practices

**Date:** 2026-08-30 · **Status:** accepted

## Context

`_route_extraction` decided a photo was unreadable when any of these held:
`is_medical_order=false`, `document_number` or `insurer_name` in
`illegible_fields`, or neither `document_number` nor `patient_full_name`
present. It never looked at `practices`.

That sent a patient who photographed a usable order back to reshoot because
the DNI was cropped, the name was a scribble, or the insurer line did not
scan. The staged flow already collects those fields (insurer ask, sede, DNI).
Asking for another photo for identity wasted the two-photo budget and, on
the second miss, derived.

The practices are the reason the order exists. Identity can be asked.

## Decision

A successful vision call is a read when `is_medical_order` is true **and**
there is at least one extracted practice. Identity missing or listed in
`illegible_fields` is not a retake.

Zero practices, or `is_medical_order=false`, still consume the photo budget
(`MAX_ATTEMPTS["foto"]` = 2) and reuse the existing reshoot / unreadable
copy. A pipeline exception (download, storage, LLM) still derives immediately
and does not spend that budget.

The vision model, extraction prompt and `OrderExtraction` schema are
unchanged. Confirming the practice list on WhatsApp is a later change.

## Consequences

- A photo that yields practices proceeds into the existing chain even when
  DNI, name or insurer are blank or illegible.
- The two-photo ceiling is now about "no practices / not an order", not
  about identity quality.
- Operators still see the raw extraction, including `illegible_fields`.
