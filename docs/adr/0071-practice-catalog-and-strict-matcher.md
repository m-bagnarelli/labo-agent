# ADR 0071 — The laboratory's practice catalog, and a matcher that never picks among several

**Date:** 2026-10-05 · **Status:** accepted · **Roadmap:** Practice catalog #1  
**Supersedes:** ADR 0069 (the mock's Nomen edited row by row from the panel)  
**Amended by:** ADR 0073 (in chat an ambiguous study goes to an operator, never to the patient), ADR 0079 (an ambiguous line the request already covers is that practice)  
**Amends:** ADR 0068 / ADR 0070 (`match_nomen` rules), ADR 0037 (ambiguous = unknown → ambiguous is its own outcome)  
**Does not change:** what is sent to LabWin (only `Abrev`), the gates blocking only outside production (ADR 0018), the photo being authoritative for practices with an order

## Context

The laboratory sent its LabWin «Listado de Nomenclador base» export: 1553
practices with Abreviación, Denominación, Sección, Días de realización and
Días para finalización. Compared with it, the mock's 69-row Nomen was
invented — TRI is TGL in LabWin, CREA is ECRE, HIE is hidatidosis — and the
matcher had three ways to be wrong against the real list:

- **First row wins.** A name or abbreviation shared by several rows returned
  the first one. The export has 36 repeated names and 27 abbreviation pairs
  that differ only in case (APB apolipoproteína B / APb acto profesional
  bioquímico).
- **Unique substring.** «Amilasa» is a substring of exactly one name, AMILASA
  EN ORINA, while the doctor means AMILASEMIA. A character substring also
  finds short names inside unrelated words.
- **Spelling key folded Roman numerals:** FACTOR XIII read as FACTOR XI.

LabWin's API does not give the days a practice is done or its turnaround;
the export does, and the bot needs them (roadmap «Practice catalog» #3).

## Decision

1. **A per-tenant catalog in Postgres** (`practice_catalog`): abbreviation
   exactly as LabWin writes it (case included, unique per tenant), name,
   `realization_days` (weekdays 0 = Monday … 6 = Sunday) and
   `turnaround_days` (working days; 0 = not known). No section, code or price
   (Mariano). Rows in a «NO USAR» section are left out on import; the
   section is not stored.
2. **Panel «Configuración → Prácticas»** shows the catalog in every
   environment: search, add, update, delete (admin), and «Importar» a CSV or
   xlsx export that **replaces** the catalog after a preview of what it adds,
   changes and removes. Exact duplicate abbreviations are refused. The first
   list comes from an import: adding one practice to an empty catalog is a
   409 `not_imported` (a one-row catalog would become staging's whole
   Nomen). No revisions yet. `python -m scripts.seed_practices` does the
   same import from a file (`data/nomenclador_labdemo.csv`).
3. **Outside production, with the mock LabWin, the catalog is the Nomen the
   bot matches against** (`LabwinTables`, same fail-closed `is_mock` check as
   ADR 0069) — **unless it is empty**, in which case the mock's `data.json`
   stays, so a fresh deploy or a local run without the seed keeps working. In
   production Nomen keeps coming from LabWin; the catalog only adds days and
   turnaround (#3). `mock_nomen_rows` and its panel are removed.
4. **`resolve_nomen` returns matched, ambiguous (with up to 15 candidates) or
   unknown**, each step only when the previous found nothing:
   1. the printed abbreviation — exact case first; case-insensitive only when
      that leaves one practice (`tsh` is TSH; `apb` is ambiguous);
   2. the exact name — or one the name spells out in parentheses
      («TRANSAMINASA GOT (AST)» answers to «AST» and «transaminasa got»);
   3. the same `spelling_key`, on the same names;
   4. a single-word name written as an abbreviation («PSA», «TSH»);
   5. whole words, also on each side of a spaced dash («TSH - TIROTROFINA
      PLASMATICA»): one practice whose name and the text differ only in
      qualifiers (completo, simple, rutina, básico, total, sérico,
      plasmático, recuento) — «hepatograma completo» → HEPATOGRAMA,
      «cortisol» → CORTISOL PLASMATICO — and no other practice sharing words
      with the text. Any other difference may be a second study on the line
      («colesterol HDL LDL») or a more specific practice («amilasa» in AMILASA
      EN ORINA), so it is not a match.

   Several practices at any step — different abbreviations — are
   `ambiguous`, and so is a text that only appears inside longer names
   («amilasa»). Rows sharing one abbreviation are one practice (the mock's
   synonym rows). `spelling_key` keeps Roman numerals as written.
   `check_practices` writes `status: "ambiguous"` and `candidates` on the
   practice; it is a critical finding like `unknown`, and the photo read
   hands off naming it (ADR 0070). In chat (sin orden) an ambiguous name
   gets no `did_you_mean` (a suggestion would pick one of the candidates):
   with up to three candidates the patient chooses (`which_one`, counted —
   «análisis de orina»: ORINA COMPLETA or MICROALBUMINURIA); with more they
   are LabWin's technical variants and the model hands off
   (`several_variants`, not counted). `lookup_coverage` answers an
   ambiguous study as known, with its `options` or `several_variants`.
5. `intake` deduplicates `Determinaciones` by the exact abbreviation (APB and
   APb are two lines).

## Amendment (2026-10-06): word order and «rto»

LabWin names some practices with the qualifier last («COLONIAS RECUENTO
DE», «PLAQUETAS,RECUENTO DE»), and doctors write «RTO» for «recuento»: «RTO
DE COLONIAS» on a real order matched nothing.

- `spelling_key` expands «rto» to «recuento» before keying.
- After the spelling step, a text with two or more words matches a practice
  whose name has exactly the same words in another order (`how:
  "word_order"`). Exact equality of the words, not containment: it adds no
  candidates where the steps after it would have found several. Several
  practices with those words are ambiguous, as everywhere else.

## Amendment (2026-10-18): no silent match through part of a name

The laboratory's list of how doctors write 110 studies
(`instruccion_sinonimos_estudios.pdf`, ~1,200 written forms) run through the
matcher against the real catalog gave 16 matches to the wrong practice, with
nobody asked. All of them went through *part* of a LabWin name — what is
outside its parentheses, inside them, or one side of its dash — or through
a filler word that was really a name:

| Written | Matched (wrong) | Meant |
|---|---|---|
| prolactina | PL6 PROLACTINA (12 O 18 hs) | PRL PROLACTINA PLASMATICA-RIA |
| IgE, IgE total | IEL INMUNOGLOBULINA E (IgE) EN LAGRIMAS | IGE |
| IgA total | APX ANTI FOSFOLIPIDOS TOTALES - IgA | IGA |
| HAV total | HAI HAV - INHIBICION RELATIVA | HAG |
| Chlamydia trachomatis | CLGEN … (GENOMA) | the antigen |
| Ca++ | C724 CA (ESTOMAGO) | calcio iónico |
| ANTI, TOTALES ANTI | ALa ANTI LA («la» dropped as an article) | nothing |

- **A match through a derived alternative must beat its rivals.** When the
  name, spelling, word-order or whole-word step matches a row only by a part
  of its name, any other practice whose *whole* name has the text's words, or
  (one word) whose abbreviation is the text, makes it ambiguous; an
  abbreviation rival is listed first. The matched row's own abbreviation
  being the text keeps the match («BNP» → PEPTIDO NATRIURETICO(BNP)).
- **A short acronym that is only a parenthesis or a dash side** (four
  letters or fewer, or with digits) and is not the row's own abbreviation
  makes the row a candidate in the whole-word step, never a match — unless
  the text is exactly that word («TSH» still answers to «TSH - TIROTROFINA
  PLASMATICA», «T3 total» to the mock's T3).
- **An article that ends a name is part of it** for matching Nomen names
  (`_nomen_key`): ANTI LA keys as «anti la». `spelling_key` itself is
  unchanged — insurer words and remembered studies keep it.

Measured on 1,422 texts (the PDF's forms, the NBU names, the mock's Nomen and
the golden studies): the 16 go to an operator; nothing changes against the
mock's Nomen; 50 «anti-…» forms lose ANTI LA as their only (wrong)
candidate. One correct match becomes a choice: «CA 15-3» is C15 or C15Man
(the same study sent to Manlab) — an operator picks once with «usar
siempre».

Not covered, because no rule can tell them apart: a doctor's acronym that is
this laboratory's code for another practice (HAM is hepatitis A IgM here,
antimülleriana for doctors; CLU, BAT, APE, ANA, CCP, PCC, CBC, HPG, HCG), and
acronyms whose meaning depends on the rest of the order (ACE, FTA, CMV, HBV,
HAV, PCR). They are the laboratory's data: remembered studies, and a kind of
remembered study that always goes to an operator (roadmap «Study synonyms»).

## Amendment (2026-10-18, later): a bare acronym is a candidate

Step 4 read a single word that equals a LabWin abbreviation as that practice.
LabWin's codes are the laboratory's own; a doctor's acronym can be another
practice's code. With the laboratory's synonyms loaded as remembered studies
(ADR 0079; `data/practice_aliases_labdemo.csv`), the acronyms doctors do write
(TSH, PSA, GGT, GPT, HbA1c…) resolve at step 0, so step 4 now only adds
candidates: the word goes to an operator, together with whatever the
whole-word step finds.

- Measured against the real catalog with the synonyms loaded: 9 bare words
  stop matching — HCG, FTA, HBV, ACE, ADN (the document marks them
  context-dependent or they are ambiguous on their own) and HEM, URE, ERI,
  COA (LabWin's own codes written alone; an operator remembers them once).
  Against the mock's Nomen, the golden studies are unchanged.
- **Without remembered studies the cost is high:** against the catalog alone
  62 bare acronyms stop matching (TSH, PSA, GGT, LDH…). Any environment must
  load the synonyms before running this — production included, before it
  takes patients.

## Consequences

- The stricter matcher regresses a few names against the mock's own
  `data.json`, before any import: «antígeno prostático», «hemoglobina
  glicosilada», «proteinograma» (each is a word inside a single longer mock
  name) now derive or ask instead of matching, and the two mock rows named
  ANTIC.ANTI TRANSGLUTAMINASA IgG are ambiguous. «uro» no longer matches
  UROCULTIVO. Checked against the studies sheet's alternative names, every
  mock name and the golden scenarios' studies (162 names, 2026-10-05).
- Wherever the bot reads a real LabWin's Nomen (production's `tenants.json`
  points at the laboratory's), the chat path is not report-only: ambiguous
  studies change what the bot answers there as soon as this ships, whatever
  staging's catalog holds.
- The migration drops `mock_nomen_rows`: the three practices staging's panel
  had added (COLESTEROL, LIPOPROTEINA (A), TIROXINA TOTAL) are gone until the
  catalog is imported (the export has them).
- Until the operator can pick among candidates (#2), importing the real
  catalog into staging makes about half of the 25 most common studies derive
  (Chagas, Toxoplasmosis, Ionograma, Hierro, …). **Staging imports the CSV
  only once #2 is deployed**; until then its catalog is empty and it keeps
  `data.json`.
- With the real catalog, the preparation sheet (`data/studies_mock.csv`,
  keyed by the mock's abbreviations) misses studies whose abbreviation
  changed (TRI → TGL); the bot then says no preparation, as it does for any
  order it does not fully recognize. To realign with #2.
- Golden conversations run against the local mock with an empty catalog;
  with `scripts.seed_practices` they would run against the real list.
- A practice added with a new abbreviation is known to the bot in staging but
  not to the mock's catalog (as in ADR 0069): its protocol line shows blank
  name and code.

**Amended by ADR 0109 (2026-12-16):** there is no LabWin API and no mock: the catalog is the Nomen for every
laboratory and every environment (point 3's `is_mock` guard is gone), and the abbreviation is what the InterChg TXT
carries in each `D` record.
