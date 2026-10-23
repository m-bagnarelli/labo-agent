# ADR 0070 — An order's studies are checked against Nomen as soon as the photo is read

**Date:** 2026-10-05 · **Status:** accepted · **Roadmap:** Open gaps — «Order studies checked on read»  
**Amends:** ADR 0061 (the gates ran only inside `complete_request`), ADR 0068 (*when* the practice gate runs; not *what* matches)  
**Amended by:** ADR 0071 (the matcher: ambiguous practices carry candidates and hand off too), ADR 0073 (an operator picks the practice and the bot resumes), amendment 2026-10-19 below (an order whose studies are all unreadable hands off at once), amendment 2026-10-23 below (unread lines are not told to the patient)  
**Does not change:** the matcher (`match_nomen`: exact abbreviation, exact name, spelling key, unique substring; ambiguous = unknown), the photo is authoritative for practices with an order (no `did_you_mean` on photo studies), report-only gates in production (ADR 0018)

## Context

A staging patient (2026-10-05) sent an order with nine studies. Three were
not in the mock Nomen: «Colesterol» (ambiguous between COLESTEROL TOTAL, HDL,
LDL and the lipid panel), «Lipoproteina» and «T4 total». The bot read the
photo, told the patient «ya quedó todo anotado con OSDE», asked for the sede,
and only then ran the gates in `complete_request`, which failed and sent the
generic handoff notice. The patient answered a question that led nowhere and
never learned why a person took over.

Studies typed in chat are matched the moment they are recorded
(`record_practices`); studies read from a photo sat on the form uncoded until
`complete_request`.

## Decision

1. The practice half of `run_gates` is `gates.check_practices`, used by both
   `run_gates` and the engine, so the two readings cannot drift.
2. When a photo is read (`DeskEngine._read_order`), the read practices are
   checked against Nomen. If any is unknown, the turn hands off right there,
   without the model, with a code-owned notice naming the studies as written (amended 2026-10-06: an order's studies are no longer named — «Leí la orden. Algunos estudios los tiene que revisar una persona del laboratorio…»; studies the patient typed still are)
   (`templates.handoff_unknown_practices`). The practices report is stored on
   `orders.validated_data` (`practices` + `report`), so the operator dossier
   shows which studies failed. An order with only administrative lines gets
   the generic notice.
3. Report-only gates (`DRY_RUN=true`, production) log the finding and go on,
   as `complete_request` does. Tables that cannot be read leave the decision
   to `complete_request`, unchanged.
4. Asking the patient which study the doctor meant stays out: the order is
   authoritative (ADR 0068). Correcting it is the operator's call.
5. Copy: the read-order event no longer tells the model a fact «quedó
   anotada»; the prompt forbids saying anything «quedó anotado/registrado»
   before the system confirms the alta.

## Consequences

- An order with an unknown study derives on the photo turn: the operator gets
  coverage and DNI from the order, and asks the sede if they need it.
- `complete_request` still runs the full gates (insurer, photo acceptance,
  doctor, and practices again — Nomen may have changed in between).
- Golden: `photo_unknown_study_hands_off_on_read`,
  `photo_read_is_not_called_recorded`.
- Ambiguous names that clinically mean one study («Colesterol» → total) still
  derive; that is the practice-synonyms gap, not this decision.

## Amendment 2026-10-19 — an order whose studies nobody can read hands off at once

**Context.** The first bulk read of real orders (`scripts.order_eval`, 32
laboratory PDFs) had 3 handwritten orders where vision saw the study lines
(6, 7 and 15) and, as its prompt says, read none it was not sure of. The
desk treated them like a blurry photo: «No pude leer bien la orden. ¿Me
mandás otra foto…?», and handed off only at the second try. The scans were
clean; the handwriting was the problem, and another photo of it reads the
same. The patient spent a try for nothing.

**Decision.** In `DeskEngine._read_order`, a medical order with no study read
and `unread_practice_count > 0` hands off right there, without the model,
with `templates.HANDOFF_ORDER_UNREAD` («Recibí tu orden. Los estudios los
tiene que leer una persona del laboratorio. Te van a contactar…»). The order
goes on the request (`order_id`, `unread_practice_count`, `has_order`) so the
dossier shows it. It is not a LabWin gate: production hands off too, as it
asks for a retake today. Unchanged: not an order, or an order with no study
line in sight, asks for another photo and hands off at the second; an order
with some studies read goes on and its summary discloses the unread lines.

**Consequences.** Golden `photo_studies_unreadable`. `scripts.order_eval`
reports these orders as «Deriva: estudios ilegibles». Those orders carry the
NBU code next to each study (475, 412, 192…): reading studies by their code is
a separate idea, not decided here.

## Amendment (2026-10-23): unread lines are not told to the patient

The summary no longer carries «• N renglón(es) de la orden no se pudo leer; lo revisan en el mostrador», and the note
the model gets on the read says the laboratory checks them and not to mention them (Mariano, 2026-10-23: it is not
the patient's to know). The operator sees them in the dossier, as a warning under «Estudios». An order with study
lines but none read still hands off at once (amendment 2026-10-19). Golden `photo_unread_line_is_disclosed` became
`photo_unread_line_is_not_told`: it still writes, and no reply says «no se pudo leer» or «renglón».
