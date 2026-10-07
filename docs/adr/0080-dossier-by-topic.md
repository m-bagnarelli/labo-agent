# ADR 0080 — The dossier is composed by the API, by topic

**Date:** 2026-10-06 · **Status:** accepted · **Roadmap:** Operator panel  
**Builds on:** ADR 0027/0048 (own panel, shadcn), ADR 0073 (the operator picks practices in the dossier), ADR 0079 (a study can be several practices)  
**Does not change:** the raw fields of `GET /admin/conversations/{id}` (still returned), «Resolver prácticas», «Finalizar», the «Agente» sheet

## Context

The same real order on its second try (2026-10-06, evening) («UROCULTIVO · RTO DE COLONIAS · TIPIFICACION ·
ANTIBIOGRAMA») went through to protocol 990004, but the dossier did not say
what happened: «Prácticas leídas» listed the four lines as written, and
nothing showed that LabWin got RDC · TIP · ATB once each. The pane followed
the data model — «Pedido» (request slots, with jargon like «En persona» and
«Tiene orden»; practices hidden for orders), «Orden» (status and protocol),
«Lectura» (the vision output and gate findings) — so DNI and coverage showed
twice, the patient's name was not in the header, and what reached LabWin was
nowhere.

## Decision

1. **By topic, for Administración.** Top to bottom: what asks for the
   operator (LabWin error, «Resolver prácticas», blocking findings, the
   operator's close); then **Paciente**, **Cobertura**, **Estudios**, **Alta
   en LabWin**. Each fact once; the patient's name heads the dossier. What
   the open request still needs (`requests.needed`) shows as «Falta» where it
   belongs (DNI, cobertura, sede, the photo or the studies). Agent detail
   stays behind «Agente».
2. **The API composes it.** `app/admin/dossier.py` (`build_dossier`, pure)
   folds the request form, the order's extraction and `validated_data`, the
   last write and the operator's close into `dossier` on the detail response.
   Codes, not Spanish: the panel owns operator copy.
3. **Estudios: one row per line, and what it became.** The gate rows (one per
   practice under the same `as_written`, ADR 0079) are grouped by line. A
   line whose practices all came with an earlier line is `included` («Ya
   incluida»): LabWin gets each practice once. Other states: `to_resolve`,
   `not_in_nomen`, `removed`, `administrative`, `unchecked` (gates not run
   yet). A walk-in's studies come from the form. On a closed case a line the
   bot could not resolve reads «Pasó a una persona», not as a to-do.
4. **Findings are live or history.** Gate findings other than practices
   (picker) and doctor (shown under Alta) lead while the case is open and
   move under Alta once it is done or finalized (the rule the panel already
   had).

## Consequences

- The panel stops reading `request`, `order` and `extraction` for the
  dossier; they stay in the response for scripts and the runbook recipe.
- The latest order and operator close of the conversation may belong to an
  earlier request of the same patient: with a request, only its own order
  (`requests.order_id`) and a close after it count.
- A coverage-sheet name and the order's wording both show only when they
  differ.
