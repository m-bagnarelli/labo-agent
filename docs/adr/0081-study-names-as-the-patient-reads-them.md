# ADR 0081 — Study names as the patient reads them

**Date:** 2026-10-06 · **Status:** accepted · **Roadmap:** Practice catalog #6  
**Builds on:** ADR 0079 (a study can be several practices), ADR 0074 (days and results in the closing)  
**Amends:** ADR 0025/0059 (the summary and the closing list the studies by their Nomen names, comma-separated)  
**Amended by:** 2026-10-23 below (an order's lines as written)  
**Does not change:** what is sent to LabWin (each `Abrev` once), the confirmation fingerprint, the dossier (operators keep LabWin's names)

## Context

The first UROCULTIVO order that went through on staging ended its summary
and closing with «Estudios: COLONIAS RECUENTO DE, TIPIFICACION DE GERMENES,
ANTIBIOGRAMA». The patient's order says «Urocultivo»; the three names are
LabWin's parts of it, in LabWin's index form (upper case, no accents, the
subject first: «COLONIAS RECUENTO DE»), on one long line.

## Decision

1. **A study of several practices is named once, as written.** A line that
   resolves to several practices (a remembered study, ADR 0079, or an
   operator's choice of several) is listed by the line («Urocultivo»), not by
   its parts. A line whose practices an earlier line already brought is not
   listed. A single-practice line keeps its Nomen name (ADR 0068: the patient
   sees what was matched). `practice_names` / `study_practices`
   (`app/services/desk/tools.py`).
2. **Reading order and sentence case** (`app/services/study_names.py`,
   `readable_study`): an inverted name ending in «DE / DEL / DE LA» after a
   known operation (RECUENTO, TIEMPO, PRUEBA, REACCION, TEST, DOSAJE, …)
   reads forward («Recuento de colonias», «Tiempo de protrombina»); words in
   upper case are lowered except acronyms and letters (four letters or fewer
   and not a listed Spanish word: «TSH», «HIV», «Vitamina A»), with IgG/IgM
   spelled so, «-cion» → «-ción» and the accents of a short list of common
   words («ácido úrico», «gérmenes»). Words already in mixed case stay. It
   never rewrites a word: an unknown one is only lowered.
3. **One per line** when there are several: «• Estudios:» then «– …» lines;
   one study stays on the bullet («• Estudios: Urocultivo»).
4. **Days and results speak of the same studies:** «Días para Urocultivo»
   (the days all its practices are done), not «Días para Recuento de
   colonias»; the results line and the lookup's days line use the readable
   name too.

## Consequences

- An eponym is lowered («Recuento de addis»); accents outside the list stay
  missing («Hemoglobina glicosilada» is fine, «Proteina» would not be if it
  were not listed). The list grows as orders show what reads wrong.
- A remembered study is named as the order or the patient wrote it; a
  doctor's shorthand remembered for several practices would show as written.

## Amendment (2026-10-23): an order's lines as the order wrote them

On staging a summary listed «Tirotrofina plasmatica - RIA», «Cortisol plasmatico,RIA» and «Testosterona plasmatica -
RIA» for an order that said «TSH», «Cortisol» and «Testosterona total». LabWin's names, even made readable, are not
what the patient recognizes, and §1's reason for them (the patient sees what was matched, ADR 0068) does not hold: a
patient cannot tell «Tirotrofina plasmatica» is the right practice for «TSH». So the summary and the closing list an
order's lines as written, in sentence case («TSH», «CT», «Hemograma»), including a spelling the matcher forgave
(«Epatograma» stays «Epatograma»; Mariano, 2026-10-23) and a line an operator resolved. The dossier keeps LabWin's
names: the operator checks the practice there. A walk-in (no order) still lists each study by its Nomen name, since
the patient's typing («tsh») is not a better label. What LabWin gets is unchanged. Golden `photo_misspelled_study`
now expects «Epatograma» and «Glusemia».
