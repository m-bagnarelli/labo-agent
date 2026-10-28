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
- **S5** (questions). Unchanged: a preparation question during the conversation hands off (the prompt is not
  touched in this feature; a `lookup_preparation` tool would be a separate decision).
- **S6** (load). `data/study_preparations_dralorenzatti.json` holds the 11 texts and the proposed mapping;
  `scripts.seed_study_preparations` loads it into a laboratory that has none (refuses otherwise, as prices do).
  Gapped texts stay without practices (pending): MICOLOGICO PIES (conditional on the feet), CALCEMIA CALCIURIA
  (combined protocol), COPROCULTIVO (text cut off). Staging only until the biochemist validates the mapping.
- **S7** (biochemist). Her validation page gets the gaps and the mapping as follow-ups.

## Tasks

| ID | Specs | Route | Status | Commit |
|----|-------|-------|--------|--------|
| T1 | S2, S3, S6 | inline | ☐ model, migration, repository, admin API, panel section, data file + seed script | |
| T2 | S4 | inline | ☐ tables carry preparations; closings quote them | |
| T3 | S1–S7 | inline | ☐ ADR, architecture, database, assumptions #3, changelog, roadmap, AGENTS Estado; staging load; validation page | |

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
