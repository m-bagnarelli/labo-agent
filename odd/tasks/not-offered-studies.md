# Studies the laboratory does not do

Objective: the bot says «no lo hacemos» for what the laboratory does not do, instead of «sí» (PPD) or «decime el
nombre exacto» (ecografía). Branch `feat/not-offered-studies` (worktree `../labo-agent-not-offered`), two stacked PRs.
Test runner: `uv run pytest` (tests only for console permissions and the webhook, ADR 0088); golden `--only` with OK.

## Specs

- **S1** (source). The biochemist, 2026-10-24 (`q-pac-no-hacen`): «No se hace ninguno de esos estudios. "test rapido
  de HIV" no existe pero el laboratorio si hace estudio de HIV, que es de un dia para el otro.» The question listed
  «ecografía, electrocardiograma, Holter, placas, PPD, mielograma y test rápido de HIV».
- **S2** (what is not a clinical analysis — code list, every laboratory). Mariano 2026-10-26: «no me gusta la idea de
  mezclas en las practicas cosas que Labwin no tiene». Ecografía, electrocardiograma, Holter, placas/radiografía,
  mielograma, tomografía, resonancia, mamografía: a fixed list in code next to `_CATEGORY_PRACTICES` (ADR 0037),
  matched by word family, checked before the catalog (LabWin's ECO and ECG are other practices).
- **S3** (a LabWin practice this laboratory does not do). PPD is in the catalog: a «No se hace» flag on the catalog
  practice, set in the panel; its synonyms inherit it. The flag survives a catalog re-upload. Approved: «Si, me parece
  bien.»
- **S4** (what the patient hears). Every path where a study is named — coverage, price, a walk-in's studies, an order
  photo — says it with code's text: «En el laboratorio no hacemos ecografías.» A walk-in or order keeps its other
  studies; the line never reaches LabWin. An order with nothing else hands off as an order with no studies.
- **S5** (not in scope). HIV turnaround (catalog says 3 working days, she says next day) is the laboratory's LabWin
  data: a question back to her, not code. «Cualquier estudio se puede hacer particular sin orden» is today's
  behavior.

## Tasks

- T1 (S2, S4) code list + every path + dossier status + docs — inline — done 8ed96fc (RED 7/8 on main, GREEN 8/8; suite 184)
- T2 (S3, S4) catalog flag: migration, re-upload keeps it, panel toggle, gates — inline — done (RED 4/5 unit on T1, GREEN 6/6; suite 190; migration down/up OK)

## Log

- L1 (2026-10-26, Mariano): «sigamos con la validación de la bioquímica»
- L2: item 7 of the 2026-10-24 action plan. JSON list proposed; Mariano: «Y porque en el listado de practicas no
  agregar un flag que se utilice para determinar que esa practica el laboratorio no la hace? [...] si hacemos lo del
  json tambien tenemos que validar sinonimos que puedan aparecer, etc etc»
- L3: flag + panel-made entries proposed; Mariano: «No tanto, no me gusta la idea de mezclas en las practicas cosas que
  Labwin no tiene. investiguemos otra opcion.» Split S2/S3 approved.
- L4: «PPD» alone is a LabWin abbreviation, so the matcher offers it as a candidate (ADR 0071): the mark also drops
  candidates. Test expectations corrected to today's behavior for an unmarked PPD (`several_variants`).
- L5: an order read and closed in one turn (dralorenzatti: one sede, no DNI) replaced the model's text with the
  closing; the not-offered sentence now goes before any closing, so a summary still ends on its question.
- L6: independent verifier: S1–S3, S5 pass; S4 blocker — a hand-off or closing in the same turn (unpriced study,
  bonificación, unknown study, order with an unknown line) dropped the sentence. Fixed: `DeskTurn.not_offered` +
  `terminal_reply` put it before any turn-ending message; the order-read hand-off names it too. Recheck with the
  verifier's probe: sentence present on both hand-offs. Advisories kept as follow-ups (combined strings, opening_hours,
  stale panel client clearing the flag).
- L7: native review (RDD) of 7d0b6e6..fdedb4a, lenses risk + reliability, consent granted: approved and acknowledged
  (lineage review-71c97c23e591e6aa, authority burned). Commit 8ed96fc assessed medium/under_budget. Non-blocking
  follow-ups: a PUT without `not_done` (stale panel bundle, a script) clears the mark; no test drives the order-read
  hand-off with an unknown line; no test for a candidate list only partly marked.
- L8 (2026-10-26, Mariano: «Dale. Luego tambien mostrame conversaciones de ejemplo»): golden 3/3 passed but the patient
  read the sentence twice (model + cited). Now the model says it (tool `not_offered` + hint); code's sentence only
  before a turn-ending message. Golden rerun 3/3, no duplicate, 12 model calls.
- L9 (2026-10-26, Mariano: «Dale, ajustemos»): wording tightened — «No hacemos …» only, no «no la vamos a poder
  tomar», and the next question written in the same message even when `ask` adds buttons (the walk-in turn had
  called `ask` with no question text). Golden 3/3 twice more (11 and 12 model calls).
