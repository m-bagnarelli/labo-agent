# ADR 0106 — An insurer's per-order charges and patient notice

**Date:** 2026-10-27 · **Status:** accepted (stage 1 implemented)
**Builds on:** ADR 0067 (coverage in Postgres), ADR 0096 (particular prices: code's total, never the model's)

## Context

Mariano, 2026-10-27: «Necesitamos organizar dos cosas: La informacion general de la obra social, por ejemplo que
estudios cubre y ademas este tipo de cosas como APB material descartable y todo. En parte todo es para que el agente
tenga contexto y sepa que responder y como calcular otras cosas (por ejemplo un precio final). Pero es verdad que
tambien algunas cosas son para informarle al usuario.»

An insurer row had one free text, «Condiciones de atención». The bot only cites a line of it when a patient asks about
one study, so a general condition never reached the patient: APRES's «Se cobra el APB ($25.000) y el material
descartable ($3.000).», nor any of the 87 texts in `labdemo` («Abona Acto Profesional Bioquímico $17.000», «Concurrir
con DNI y Credencial digítal»). Nothing in it can be added up into a price either.

Established health-insurance models keep these apart. HL7 FHIR R4 `InsurancePlan` holds the plan's general costs
(`plan.generalCost`: type, cost, comment) separately from the costs and limits per benefit (`plan.specificCost`,
`coverage.benefit.limit`; https://hl7.org/fhir/R4/insuranceplan.html).

## Decision

The insurer's information is organized in four blocks, delivered in stages:

| Block | Stage | What code does with it |
|---|---|---|
| 1. Per-order charges (`order_charges`: concept + whole pesos) | 1 (this ADR) | Says them; later adds them into a final price |
| 2. Rules per study (covered, not covered, copay, limit, authorization) | 2 | Answers «¿me cubre X?»; prices a request |
| 3. Patient notice (`patient_notice`: a short text) | 1 (this ADR) | Says it as written |
| 4. Internal notes (today's «Condiciones de atención») | — | Operator reference and the source for blocks 1–3 |

Stage 1:

1. **Two fields per insurer row**, edited in «Configuración → Obras sociales»: «Cargos por pedido» (up to 10 rows,
   concept as the laboratory writes it and an amount above zero) and «Aviso al paciente» (up to 500 characters).
   Revisions keep them; a revision from before restores without them. The sheet import and export carry the notice
   («Aviso al paciente»); the charges are panel-only, and an import keeps them. A panel client that does not send the
   fields (an older bundle) keeps the row's values.
2. **The patient hears them in code's words.** When `lookup_coverage` accepts the insurer, code cites them after the
   model's message and tells the model not to repeat them: «Con APRES se cobra aparte: APB $25.000 y material
   descartable $3.000.», then the notice. Every closing (registered, preingreso, walk-in) adds them after the
   authorization note, once. A particular patient hears none.
3. **The model never computes with them** (principle 1). Stage 3 adds a final price with an insurer in code: the
   charges plus each study's copay or particular price, only when every study has a rule; otherwise the desk.

## Consequences

- The old conditions text keeps working as before (per-study lines) until stage 2 replaces it.
- Which insurers charge APB, and how much, is a question for the laboratory (`q-os-apb`); the answers go into the
  panel, not the code.
