# Study preparation from the laboratory's texts (supersedes ADR 0077 decision 2 in part)

Objective: the closing quotes, verbatim, the laboratory's preparation text for each study of the order that has one;
texts are edited per laboratory in the panel. Branch `feat/study-preparation` (worktree `../labo-agent-preparation`).
Delivery: ask-on-risk. Test runner: `uv run --group test pytest -q`; golden `--only` with OK.

## Specs

- **S1** (source). The biochemist's 11 texts (2026-10-28, Mariano's Desktop): FLUJO VAGINAL, MICOLOGICO PIES,
  ORINA 24 HS, PARASITOLOGICO (serial stool + TEST DE GRAHAM), PSA, SOM, UROCULTIVO, acido vainillin mandelico,
  CALCEMIA CALCIURIA, COPROCULTIVO, EXUDADO URETRAL. Recommendation approved («Si»): «armar la preparación ahora con
  estos textos citados textual, editables por laboratorio desde el panel (como las condiciones de cobertura de la
  ADR 0106). El cierre los manda solo para las prácticas que tienen texto; todo lo demás sigue derivando a una
  persona como hoy. En paralelo cargo los 7 huecos en su página de validación.»
- **S2** (data). Per laboratory, a list of preparations: a title, a body quoted verbatim (principle 4), and the
  practices (catalog abbreviations) it applies to. One practice belongs to at most one preparation (two texts for
  one study would contradict each other: 24 h urine at 7:00 vs VMA at 8:00). A preparation with no practices is
  pending: never sent.
- **S3** (panel). «Configuración → Preparaciones»: every operator reads the list; an `admin` creates, edits (title,
  text, practices from the catalog) and deletes. Practices are checked against the catalog; a practice already in
  another preparation is refused naming it. Every edit drops the tenant's cached tables.
- **S4** (closing). The registered, preingreso and walk-in closings end with the preparation of each study of the
  order that has one, each text once even when several practices share it, in the order's order. Nothing about
  preparation otherwise (as today). A closing that hands off says nothing. Long closings already split (ADR 0093).
- **S5** (questions, rewritten by L9). Mariano: «Tenemos que trabajar en esto: "Cualquier pregunta sobre preparación
  en la conversación sigue derivando a una persona."» A `lookup_preparation` tool cites the texts when every study
  asked about has one; otherwise a person answers (approved: «si»).
- **S6** (load). `data/study_preparations_dralorenzatti.json` holds the 11 texts and the proposed mapping;
  `scripts.seed_study_preparations` loads it into a laboratory that has none (refuses otherwise, as prices do).
  Gapped texts stay without practices (pending): MICOLOGICO PIES (conditional on the feet), CALCEMIA CALCIURIA
  (combined protocol), COPROCULTIVO (text cut off). Staging only until the biochemist validates the mapping.
- **S7** (biochemist). Her validation page gets the gaps and the mapping as follow-ups.

## Tasks

| ID | Specs | Route | Status | Commit |
|----|-------|-------|--------|--------|
| T1 | S2, S3, S6 | inline | ☑ model, migration, repository, admin API, panel section, data file + seed script | 26f7d3d + baf6bf2 (PR 1) |
| T2 | S4 | inline | ☑ tables carry preparations; closings quote them | a6d7232 (PR 2) |
| T4 | S5 | inline | ☑ `lookup_preparation`, prompt, golden fixture + scenario; golden 2/2 | #241 |
| T3 | S1–S7 | inline | ☑ docs, validation page v10, staging load | #240 |

Route evidence: no Writer trigger (T2 depends on T1; one unit at a time). T1 has a migration (high-risk item 1): one
independent verifier after its checks.

## Log

- L1 (2026-10-28, Mariano): «La bioquimica me paso los siguientes archivos: '/Users/mbagna/Desktop/FLUJO VAGINAL.docx'
  '/Users/mbagna/Desktop/MICOLOGICO PIES.docx' '/Users/mbagna/Desktop/ORINA 24 HS.docx'
  /Users/mbagna/Desktop/PARASITOLOGICO.docx /Users/mbagna/Desktop/PSA.docx /Users/mbagna/Desktop/SOM.docx
  /Users/mbagna/Desktop/UROCULTIVO.docx '/Users/mbagna/Desktop/acido vainillin mandelico.docx'
  '/Users/mbagna/Desktop/CALCEMIA CALCIURIA.docx' /Users/mbagna/Desktop/COPROCULTIVO.docx
  '/Users/mbagna/Desktop/EXUDADO URETRAL.docx'»
- L2 (2026-10-28): gaps found — no general fasting rule (only PSA 8 h, calcemia 8–12 h); COPROCULTIVO cut off at
  «a 2-8»; UROCULTIVO «Taparar» and an «al acecho» block without its header; CALCEMIA embeds «lunes a sábados de 8 a
  11 hs»; ORINA 24 HS points at orina completa instructions not sent; PARASITOLOGICO does not say who gives the
  formol jar; no mapping to practices. Mariano: «Si» to the recommendation (S1).
- L3 (T1): RED (module missing) then 10/10; suite 313 passed; `alembic check` clean, downgrade/upgrade round trip on a
  throwaway test database. React Doctor: no errors, two maintainability warnings (complexity, duplicated practices
  list), the same shape as «Precios». Data file checked against the catalog: 0 problems, 3 pending.
- L4 (T2): RED 5/6 then 6/6; suite 319 passed. Walk-in puts the block as the last cited text (after the price);
  registered/preingreso append it in `_closing`. No engine-level test of `process_write` exists (none did before);
  the wiring is covered by the template tests. Worst realistic closing (7 texts) is 5378 characters → 2 messages
  (ADR 0093). Prompt untouched, so no golden run is needed.
- L5 (T3): ADR 0108 (supersedes 0077 in part); 0077 status, index, architecture, assumptions #3, changelog, roadmap
  track, runbook, README, data README, AGENTS Estado.
- L6 (verifier on 94cabf2, now 26f7d3d): S2, S3, S6 pass, no blockers (313 passed, alembic round trip, isolation, roles,
  concurrent POSTs one 201 / one 409, seed refusals, 12/12 bodies verbatim). Advisories taken: the database.md
  sentence, the docstring example, the lock before reading an edited row. Found while writing the validation page:
  the catalog's serial parasitology is PAR; the data file now maps PAR and PMF (the synonyms load PMF).
- L7: branch split into two stacked PRs (data + panel; closing + docs). RDD on: `review assess` medium,
  `under_budget` for both slices, no native review due; the migration (item 1) was covered by the verifier.
- L8: PRs #239 (data + panel) and #240 (closing + docs, stacked). Validation page v10 (2026-10-28): «Para aclarar»
  gets `q-re-prep-mapeo`, `q-re-prep-micologico`, `q-re-prep-calcemia`, `q-re-prep-copro`, `q-re-prep-uro`,
  `q-re-prep-otros` (ids in `answer_keys_all.json`); `q-re-ayuno` and `q-re-pendientes` no longer ask for the texts.
  Next: after merge and deploy, seed `dralorenzatti` and `labdemo` in staging (dry run first).
- L9 (2026-10-28, Mariano): «Tenemos que trabajar en esto: "Cualquier pregunta sobre preparación en la conversación
  sigue derivando a una persona."» Then «Que es lo que tenemos que preguntarle a la bioquimica para esto? Le traslado la
  consulta» (message drafted: fasting rule, water/mate/medication, texts for other frequent studies) and «si» to
  merging #239/#240 and building the tool now. Merged: #239 5da82d2, #240 d117831.
- L10 (T4): RED 6/6 then green; suite 325 passed. Prompt: new «Cuando pregunta cómo prepararse», the hand-off rule
  no longer lists preparation. Golden fixture `study_preparations.json` (PSA, PSAL, UROC, RDC) and scenario
  `preparation_question_cites_the_text`; `preparation_question_hands_off` (hemograma) kept.
- L11 (2026-10-28, Mariano: «Si» to golden `--only`): `preparation_question_cites_the_text` and
  `preparation_question_hands_off` 2/2, 3 model calls. PSA: «Para el PSA, estas son las indicaciones:» then the
  cited block; hemograma: hand-off with reason «no preparation text for HEMOGRAMA COMPLETO».
- L12: staging deploy 27e2dc05 SUCCESS (the one before failed on Railway's build daemon, not the code).
  `scripts.seed_study_preparations` dry run then load: `dralorenzatti` and `labdemo`, 12 each (9 with practices, 3
  pending). Pending: merge #241 (Mariano's OK), the biochemist's answers, production load.

