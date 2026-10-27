# Insurer charges and patient notice (stage 1 of structured insurer information)

Objective: an insurer's per-order charges (APB, material descartable) and a short notice reach the patient, from
structured data code can later add into a final price. Branch `feat/insurer-charges` (worktree
`../labo-agent-charges`). Delivery: ask-on-risk. Test runner: `uv run --group test pytest -q`; golden `--only` with OK.

## Specs

- **S1** (source). Mariano, 2026-10-27: «Necesitamos organizar dos cosas: La informacion general de la obra social,
  por ejemplo que estudios cubre y ademas este tipo de cosas como APB material descartable y todo. En parte todo es
  para que el agente tenga contexto y sepa que responder y como calcular otras cosas (por ejemplo un precio final).
  Pero es verdad que tambien algunas cosas son para informarle al usuario.» Structure approved («Dale, empecemos»):
  1 per-order charges, 2 per-study rules, 3 patient notice, 4 internal notes; stage 1 = charges + notice. Anchor:
  HL7 FHIR R4 `InsurancePlan.plan.generalCost` (type, cost, comment).
- **S2** (per-order charges). Each insurer row holds a list of charges, each a concept as the laboratory writes it
  and an amount in whole pesos. APRES (the biochemist, `q-os-apres`): «Se le cobra el APB ($25.000) y el material
  descartable ($3000).» Code reads them; the model never computes with them (principle 1).
- **S3** (patient notice). Each insurer row holds a short text quoted verbatim to the patient (principle 4), e.g.
  «Concurrir con DNI y Credencial digítal». Empty = nothing said.
- **S4** (when the patient hears them). When the bot confirms it works with the insurer (`lookup_coverage`
  accepted), and in every closing (registered, preingreso, walk-in) next to the authorization note. Code's text,
  once per message; a particular patient hears none. Assumption: charges read «Con APRES se cobra aparte: APB
  $25.000 y material descartable $3.000.», shown to Mariano in golden transcripts before the PR.
- **S5** (panel). «Configuración → Obras sociales» edits both: charges as rows (concept + amount), notice as text.
  Revisions keep them; an older revision restores without them. The sheet import and export carry the notice
  («Aviso al paciente»); charges are panel-only in stage 1, and an import keeps them.
- **S6** (not in scope). Per-study rules and a final price with an insurer (stages 2 and 3). The old conditions text
  keeps working as today.

## Tasks

| ID | Specs | Route | Status | Commit |
|----|-------|-------|--------|--------|
| T1 | S2, S3, S5 | inline | ☑ data model, migration, admin API, import/export, panel editor | c0aeced + fix (data PR) |
| T2 | S4 | inline | ☑ coverage accept + closings, tool hint; golden 2/2 | patient PR |
| T3 | S1–S6 | inline | ☑ ADR, architecture, database, changelog, roadmap; staging APRES after deploy | #227–#229 merged |

Route evidence: no Writer trigger (T2 depends on T1; one unit at a time). T1 has a migration (high-risk item 1): one
independent verifier after its checks.

## Log

- L1 (2026-10-27, Mariano): «Necesitamos organizar dos cosas: La informacion general de la obra social, por ejemplo
  que estudios cubre y ademas este tipo de cosas como APB material descartable y todo. En parte todo es para que el
  agente tenga contexto y sepa que responder y como calcular otras cosas (por ejemplo un precio final). Pero es
  verdad que tambien algunas cosas son para informarle al usuario.»
- L2 (2026-10-27): four blocks proposed (FHIR `generalCost` / `specificCost`); Mariano: «Dale, empecemos».
- L3: found while probing item 3 — only per-study lines of the conditions text ever reach the patient; APRES's
  sentence and labdemo's 87 general texts never do.
- L4 (T1): RED for `OrderCharge` and for an older panel bundle clearing the charges (same class as #220's `not_done`); fixed by keeping fields the client did not send. Suite 233 passed; `alembic check` clean and a downgrade/upgrade round trip; `tsc` clean; React Doctor 74 as on main once the charges editor became its own component. Prettier is not used in `admin-ui` (no config): never run it on a file.
- L5 (T2): RED 4/6 then green; `templates.insurer_notes`, cited on `lookup_coverage` accepted with `notes_hint`, passed to the three closings, deduped on a walk-in. Golden scenarios `insurer_with_charges_hears_them` and `walk_in_with_charges_hears_them_at_the_closing` (fixture row APRES) waiting for Mariano's OK. ADR 0106 written.
- L6 (2026-10-27, Mariano: «dale»): golden `insurer_with_charges_hears_them` and `walk_in_with_charges_hears_them_at_the_closing` 2/2, 4 model calls. «Sí, trabajamos con APRES.» then the charges line and the notice; the walk-in closing ends with both after the hours. The model did not repeat them.
- L7 (verifier on c0aeced): S2, S3 pass; S5 three blockers — import preview listed the charges as a missing column on every import; `scripts.import_coverage` wiped panel-only charges and notices; the panel turned «3.000,00» into 300000. One correction batch: `columns_missing` from the header aliases, `script_present_fields` + `combine` in the script, cents refused in the panel; advisories taken: no bare «Aviso» header, export width for the new column. RED observed for both server fixes. Recheck: all three pass (the script run end to end against the test database).
- L8 (2026-10-27, Mariano: «si, mergealos en ese orden»): #227, #228 (c9fa5fc) and #229 (840856c) merged and deployed. Staging `dralorenzatti` APRES: charges APB $25.000 and material descartable $3.000 (revision 22, dry run first); the panel editor shows both rows. Found: «Condiciones de atención» still claims the bot quotes it whole — copy fix belongs to stage 2. Stage 1 closed.
