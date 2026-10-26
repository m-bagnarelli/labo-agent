# ADR 0103 — Studies the laboratory does not do

**Date:** 2026-10-26 · **Status:** accepted (implemented)
**Builds on:** ADR 0037 (categories are not studies), ADR 0071 (one matcher for chat and orders)

## Context

The biochemist, asked about «ecografía, electrocardiograma, Holter, placas, PPD, mielograma y test rápido de HIV»
(2026-10-24): «No se hace ninguno de esos estudios. "test rapido de HIV" no existe pero el laboratorio si hace
estudio de HIV, que es de un dia para el otro.»

The bot got these wrong in two different ways:

- **Not in LabWin** (ecografía, electrocardiograma, Holter, placas, mielograma). The matcher found nothing, so the
  bot asked the patient for the study's exact name: a loop that ends in a hand-off. Worse, two of their short names
  *are* LabWin abbreviations in this catalog: ECO is esterified cholesterol and ECG is ECHO IgG, so «¿hacen eco?»
  could come back «sí».
- **In LabWin, not done here** (PPD, as MANTOUX INTRADERMORREACCION). The matcher found it, and the bot said yes.

Three places for the list were weighed. A list of names in `tenants*.json` duplicates what synonyms already solve
(Mariano: «si hacemos lo del json tambien tenemos que validar sinonimos que puedan aparecer»). Adding ecografía and
the rest to the catalog as panel-made rows mixes in what LabWin does not have (Mariano: «no me gusta la idea de
mezclas en las practicas cosas que Labwin no tiene»). The model deciding from a prompt line would break principle 1.

## Decision

1. **What is not a clinical analysis is a fixed list in code** (`app/services/not_offered.py`), the same for every
   laboratory, like the categories of ADR 0037. It matches by word family, not by name: prefixes (`ecograf`,
   `electrocardiogra`, `holter`, `radiograf`, `mielogra`, `tomograf`, `resonancia`, `mamograf`) and whole words
   (`eco`, `ecg`, `ekg`, `rx`, `placa`). Variants («eco abdominal», «Rx de tórax») need no synonyms. It is checked
   **before** Nomen, so «eco» is never LabWin's ECO.
2. **A LabWin practice this laboratory does not do carries a flag on its catalog row** (`practice_catalog.not_done`,
   «Configuración → Prácticas» → «El laboratorio no la hace»). Its synonyms inherit it; a candidate list drops it; a
   catalog import keeps it, since LabWin's export has no such column (the import preview does not count it as a
   change). The patient hears the study named as written: «En el laboratorio no hacemos PPD.»
3. **The tool decides; the model says it once.** `lookup_coverage`, `lookup_price` (the rest is still priced) and
   `record_practices` (the rest is still recorded; with nothing else, nothing is recorded and no attempt is counted)
   return `not_offered`, and the model says it in one short sentence («No hacemos ecografías.»). When the turn ends in
   code's own message — a summary, a closing, a hand-off — that message replaces the model's text, so code's sentence
   goes first: «En el laboratorio no hacemos ecografías.» (several: «… ecografías ni electrocardiogramas.»). A first
   version also cited code's sentence after the model's message; golden showed the patient reading it twice.
4. **On an order** the line gets status `not_offered`: never sent to LabWin, never listed in the summary or closing,
   shown in the dossier as «No lo hace el laboratorio». The rest of the order goes on. An order with nothing else
   to load hands off as an order with no studies, with the sentence before the hand-off notice.

## Consequences

- A laboratory that does electrocardiograms would need the list per laboratory; today none does. The same call as
  global synonyms (ADR 0079 amendment).
- «test rápido de HIV» is HIV (LabWin's), not «no se hace»: the laboratory does HIV. Its turnaround (3 working days in
  the catalog, «de un día para el otro» per the biochemist) is the laboratory's LabWin data, not this list.
