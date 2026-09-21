# ADR 0054 — Closing is a registered order, never a turno

**Date:** 2026-09-21 · **Status:** accepted  
**Amended by:** ADR 0059 (`coverage_name` is the confirm label, written as given)  
**Amends:** ADR 0044 (closing compose stops before inherited prep/hours)

## Context

A sin-orden alta (hepatograma, particular, Sede Centro, protocol 990002)
closed with «Tu turno es en Sede Centro, protocolo 990002». The brief had
sede, protocol, and coverage. There is no appointment. The opening hours
appended after that sentence then read as the reserved time.

## Decision

`closing` compose uses one shape: «Listo, quedó registrada en {sede}.» Then
«Protocolo {número}.» when `protocol_number` is set, and «Cobertura {nombre}.»
when `coverage_name` is set. Authorization and order-validity days stay
facts when the brief has them. The words «turno», «cita», and any reserved
time are forbidden. `render()` still appends preparation and hours. No
patient-sentence template returns to `render()`.

## Consequences

- The patient hears a registered order and a protocol number.
- Hours and fasting stay in the inherited block, after that sentence.
