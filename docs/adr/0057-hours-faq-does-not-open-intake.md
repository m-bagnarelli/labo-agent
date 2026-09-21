# ADR 0057 — Hours FAQ does not open an alta

**Date:** 2026-09-21 · **Status:** accepted  
**Amends:** ADR 0044 (hours FAQ compose names sede and day, then stops)

## Context

«¿Dónde atienden?» was an `hours_faq` with the three sede names and no day.
Compose added «¿En cuál querés sacarte los análisis?». The act did not ask
for a sede or a study. The code already pastes the hours.

## Decision

On `hours_faq`, compose names the single sede or the day when the brief has
one, or says we attend at the listed sedes, and stops. It does not ask which
sede, which study, or whether they want tests. Hours stay in `cite_verbatim`.

## Consequences

- A where-do-you-attend question gets the sedes and the pasted hours.
- Intake starts on a later message, when the patient actually asks for it.
