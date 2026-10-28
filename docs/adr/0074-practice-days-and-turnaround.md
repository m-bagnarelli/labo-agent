# ADR 0074 — The days each study is done, and when results are ready

**Date:** 2026-10-06 · **Status:** accepted · **Roadmap:** Practice catalog #3  
**Builds on:** ADR 0071 (the catalog holds LabWin's «Días de realización» and «Días para finalización»)  
**Amends:** ADR 0055/0056 (the closings and `opening_hours` quote the sede's hours unchanged), ADR 0068 («por» and «con» are filler words in the spelling key)  
**Does not change:** the sede's hours strings (curated, quoted), preparation notes

## Context

Some practices are done only on certain weekdays (CHAGAS PCR Monday to
Thursday, HLA-DQ Monday to Wednesday), and each has a turnaround in working
days. The bot told every patient «acercate en el horario de atención», which
sends someone with a Thursday-only study on a Saturday. Mariano: give the
days every study shares crossed with the sede's hours, each study's days
when they share none, the days also when the patient asks «¿cuándo puedo ir
a hacerme X?» without an order, and «Los resultados están en N días hábiles»
— the longest of the order, and nothing when a practice's turnaround is 0
(not known).

## Decision

1. `services/practice_schedule.visit(sede hours, studies)`: for each weekday
   the sede's own clause gives the hours (`hours_clause_for_day`,
   `hours_span`); the days every study with known days shares are said
   **only when they narrow** the sede's days («Días y horario: Lunes, Miércoles
   y Viernes de 7:00 am a 12:00 pm»). Days equal to the sede's leave the
   curated «Horario» as it is. No shared day: one «Días para X: …» row per
   study. A study the catalog does not know, or with no days, says nothing
   about days. Results: the longest turnaround, only when every study has one.
2. The catalog travels with the LabWin tables in every environment
   (`GateTables.timing`, abbreviation → days and turnaround).
3. Both closings («quedó registrada», «Acercate a») use it: «Días y horario»
   replaces «Horario» when it narrows, plus «Días para …» and «Resultados: en
   N días hábiles». With an order the studies are the gates' matched
   practices; without one, the form's.
4. `opening_hours` takes `practices` (names or null): it matches them
   (records nothing) and cites, per sede, the studies' days instead of the
   sede card, and the results line once. The prompt tells the model to pass
   the studies named or already recorded when the patient asks when to come.
5. «por» and «con» are filler words in `spelling_key`: «chagas por PCR» is
   CHAGAS PCR, «toxoplasmosis con IgG» is TOXOPLASMOSIS con IgG. No new key
   collisions in the catalog (checked on all 1552 rows).

## Consequences

- Production reads the catalog too: once it is imported there, its closings
  say days and results; with an empty catalog nothing changes.
- Studies that must be drawn at a set hour (roadmap «Studies with their own
  time») are still open: the export has days, not hours.

## Amendment 2026-10-28

Weekdays are shown lowercase except the first word of the line («Lunes,
miércoles y viernes de 7:00 am a 12:00 pm»), as Spanish writes them. In a
laboratory with one sede, the chat's hours cite «Dirección: …» and «Horario: …»
(or «Días para X: …») instead of «Sede X: …», and the walk-in and preingreso
closings say «Acercate al laboratorio» (Mariano, after dralorenzatti's
conversation of 2026-10-28).
