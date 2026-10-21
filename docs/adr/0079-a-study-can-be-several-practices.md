# ADR 0079 — A study can be several practices

**Date:** 2026-10-06 · **Status:** accepted · **Roadmap:** Practice catalog #5  
**Builds on:** ADR 0073 (an operator picks the practice; «usar siempre esta»), ADR 0071 (a matcher that never picks among several)  
**Amends:** ADR 0073 (one practice per pending line, remembered as one abbreviation), ADR 0071 (an ambiguous line is always a person's call)  
**Does not change:** what is sent to LabWin (only `Abrev`, each once), report-only gates in production, the confirmation before the alta, the order being authoritative for practices

## Context

A study, as a doctor writes it or a patient names it, is not always one
LabWin practice. The laboratory confirmed that a «UROCULTIVO» is loaded as
three: `RDC` (COLONIAS RECUENTO DE), `TIP` (TIPIFICACION DE GERMENES) and
`ATB` (ANTIBIOGRAMA). A real order on 2026-10-06 read «UROCULTIVO · RTO DE
COLONIAS · TIPIFICACION · ANTIBIOGRAMA»: the heading matched nothing, and
TIPIFICACION and ANTIBIOGRAMA matched several practices each (TIP / TIPBAT /
TIPBAT2 / TIPFVD; ATB / ATB2 / ATBBAT / ATBBAT2 / ATBFVD), so the request
was handed off.

`practice_aliases` ("studies remembered for good") held one abbreviation per
study, and «Resolver prácticas» one practice per line, so neither could say
what LabWin does. Telling the vision to drop such a heading would lose the
order that says only «UROCULTIVO».

## Decision

1. **A remembered study is a list of practices.** `practice_aliases.abrev` /
   `nombre` become `practices` JSONB `[{abrev, nombre}]` (existing rows: a
   one-item list). The matcher's step 0 resolves the study to all of them,
   while every abbreviation is still in Nomen (`NomenMatch.also`). The order
   check writes one `validated_data.practices` row per practice under the
   same `as_written`; the chat path records one form entry per practice.
2. **The operator can pick several practices for a line.** «Resolver
   prácticas» ticks one or several (or «Quitar»); `POST …/practices` takes
   `abrevs` per choice. «Usar siempre» remembers the whole list. Combos like
   «TSH-T3-T4» no longer need «Finalizar».
3. **A line the request already covers is that practice** (`covered_by`).
   An ambiguous line whose candidates include exactly one practice already
   matched on the same request resolves to it: under «UROCULTIVO» (RDC +
   TIP + ATB), TIPIFICACION is TIP and ANTIBIOGRAMA is ATB. The code still
   never chooses among several on its own: the request names the practice.
   With none or several of the candidates present, a person picks, as
   before. Same rule on the order and in chat.
4. **Studies can be remembered without a case.** «Configuración → Prácticas
   → Nombres recordados»: an `admin` writes the study and ticks its
   practices from the Nomen the bot reads (`GET/POST
   /admin/config/practice-aliases[/nomen]`).
5. What an operator chose for this request beats what is remembered: the
   gates re-run with the request's choices instead of a remembered study of
   the same name.
6. The summary and closings list each practice once (by abbreviation); a
   «¿hacen urocultivo?» lookup answers with the study's name, not its first
   practice's.

## Amendment (2026-10-18): a remembered study's key keeps short acronyms

Loading the laboratory's synonyms (~1,300 written forms) showed that
`spelling_key`, the key a remembered study was stored and looked up by, folds
words of four or five letters: ASTO (antiestreptolisinas) keyed like AST
(GOT), ATTG like ATG, TBio like TBII, AcHBs like AcHBe, and «anti Ro/La»
like «anti-Ro» (the trailing «La» dropped as an article). Remembering one
would have answered for the other, and remembering both would have kept only
the last.

- Remembered studies are keyed by `alias_key`: words of five letters or fewer
  as written (accents and case aside), longer words with the spelling
  tolerance («urocultibo» is still UROCULTIVO), a trailing article kept. The
  same key stores them (`PracticeAliasRepository.remember`), looks them up
  (`resolve_nomen` step 0) and shapes an operator's choices for the request
  (`_chosen_keys`).
- A data migration rekeys the stored rows. The new key only tells apart texts
  the old one merged, so no two rows can collide.
- Measured on the draft: 1,305 forms, 1,305 distinct keys (five collisions
  with `spelling_key`), each resolving to its mapping.

## Amendment (2026-10-21): the synonyms file is loaded into every laboratory

How doctors write a study does not depend on the laboratory, so Mariano asked
for the synonyms to be global. `practice_aliases` stays per tenant (the panel
adds a laboratory's own); what becomes global is the load:
`scripts.seed_practice_aliases` without `--tenant` checks the file against
every laboratory's catalog and writes all of them or none. A laboratory with
no catalog (production, which reads Nomen from its LabWin) is skipped.

- A synonym points at LabWin abbreviations, and those are each laboratory's
  own («HCG» is hepatitis C genome in this one). Today every laboratory with
  a catalog shares the same one (`dralorenzatti` and `labdemo` are the same
  laboratory), so loading the same rows everywhere is exact.
- The check only proves an abbreviation exists in a catalog, not that it
  means the same practice there. Before a laboratory with a different
  catalog joins, the synonyms need a laboratory-independent target (the
  study's name or its NBU code) that each laboratory maps to its own
  abbreviation; that change gets its own ADR.

### The panel writes synonyms globally too (2026-10-21)

Loading the file into every laboratory was not enough: a synonym added from
the panel stayed in the operator's laboratory, and the two drifted (four in
`dralorenzatti`, one in `labdemo` within a day). Mariano chose that the panel
write globally too:

- «Agregar sinónimo» and «Guardar como sinónimo para próximas órdenes»
  (`PracticeAliasRepository.remember_everywhere`) write the operator's
  laboratory, checked against its Nomen as before, and every other laboratory
  whose practice catalog has each abbreviation under the same name as the
  operator's catalog. So «valid while they share a catalog» is checked, not
  assumed: a laboratory where the code names another practice, or with no
  catalog, is left out. (The script still checks abbreviations only.)
  A condition (ADR 0091, «TG» → TGL next to a lipid profile) travels with
  the synonym, and its practices must match the same way.
- «Quitar» (`delete_everywhere`) removes the study's key from every laboratory
  that has it. The id must still be the operator's laboratory's: another
  laboratory's id is a 404.
- The bot's tables are refreshed for every laboratory written.
- Who may do it does not change: an admin adds and removes in «Sinónimos»;
  any operator saves one while choosing a practice. This is a deliberate
  exception to one laboratory per operator session (principle 6), limited to
  synonyms and valid while the laboratories share a catalog. The panel says
  so: «Se guarda para todos los laboratorios» / «Se quita para todos los
  laboratorios».
- Permission tests (`tests/test_practice_aliases.py`, ADR 0088) cover adding,
  removing, another laboratory's id and an operator's 403.

## Consequences

- With «UROCULTIVO» remembered as RDC + TIP + ATB, both that order and an
  order with only «UROCULTIVO» go through without a person.
- The table keeps its name (`practice_aliases`); docs and the panel call
  them studies. Renaming would touch the model, the repository, the route
  and the panel for no behavior change.
- `covered_by` looks only at the candidates the matcher offers (up to
  `MAX_CANDIDATES`).
- A coverage verdict for a study of several practices («¿lo cubre mi obra
  social?») is still evaluated on its first practice.
