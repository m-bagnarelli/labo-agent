# ADR 0060 — Sin orden is a walk-in, not a LabWin alta

**Date:** 2026-09-21 · **Status:** accepted  
**Amends:** ADR 0034 (sin-orden used to `POST /Pacientes` after DNI and confirm)

## Context

A patient without an order (hepatograma, particular, Sede Centro) was
registered in LabWin and received a protocol number. There is no order to
load. The desk only needs the study, whether we do it, the coverage, and
which sede they will visit.

## Decision

`estudio_sin_orden` still matches practices to Nomen and settles coverage
or particular, then asks the sede. Once the sede is known, `decide()` emits
`Closing(walk_in=True)` and moves to `DONE`. It does not ask for a DNI, show
`ConfirmList`, or enqueue `labwin_create_order`. No `orders` row is created.

Compose says «Acercate a {sede}.» and the coverage label. Code appends
preparation and that sede's hours. Preparation for this path is resolved from
the matched abbreviations on the request, because there is no order
extraction. Unmatched studies, unknown insurers, and critical gates still
hand off. A photo order, including particular with a photo, still writes.

## Consequences

- The patient is told to come to the sede they picked. There is no protocol.
- The dossier does not list DNI as missing on a sin-orden request. Pedido shows the matched practice. Orden does not show a protocol or a write status; it says there is no alta and the patient comes to the sede.

**Amended by ADR 0109 (2026-12-16):** no order is written to LabWin anymore either; an order is queued for the sede's
InterChg TXT. A walk-in still creates no order and is never queued.
