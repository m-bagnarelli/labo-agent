# ADR 0055 — Present inherited opening hours

**Date:** 2026-09-21 · **Status:** accepted  
**Amended by:** ADR 0056 (closing hours line is prefixed with the sede name)  
**Amends:** ADR 0052 (sede sheet and hours FAQ append the curated hours string)

## Context

Patient-facing hours were the tenant string as stored: `Lunes a viernes de
7:00 a 12:00`, and Norte's Saturday clause in lowercase (`sábados`). Clock
times had no am/pm. Fasting copy (`12 horas de ayuno`) is a duration and
must stay a duration.

## Decision

`present_opening_hours` runs only when the patient will read the string:
the hours FAQ cite, the closing hours block, and the sede-sheet hours line.
Weekday names are capitalized (`viernes` → `Viernes`, `sábados` →
`Sábados`). A `H:MM` clock from 1 to 11 gets `am`; 12 gets `pm`. Hours
above 12 are left as written. The stored tenant text is not rewritten.
Day filtering still reads the raw string. Preparation and coverage
conditions are not passed through this function.

## Consequences

- Norte reads `Lunes a Viernes de 7:30 am a 11:30 am, Sábados de 8:00 am a 11:00 am`.
- `12 horas de ayuno` is unchanged.
