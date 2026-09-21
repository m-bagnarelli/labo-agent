# ADR 0056 — Closing hours are labeled with the sede

**Date:** 2026-09-21 · **Status:** accepted  
**Amends:** ADR 0055 (closing appended the formatted hours with no label)

## Context

After a registered order, code appends fasting and then the sede's hours.
The hours line was only the window (`Lunes a Viernes de 7:00 am a 12:00 pm`).
Next to the alta sentence it read as a reserved time. The hours FAQ already
prefixes the sede name.

## Decision

The closing hours cite uses the same line as the FAQ: `{sede}: {hours}`.
Preparation and coverage conditions stay unlabeled inherited text. A missing
sede (`(sede pendiente)`) does not get a fake label; that path has no hours.

## Consequences

- Centro's closing block ends with `Sede Centro: Lunes a Viernes de 7:00 am a 12:00 pm`.
