# ADR 0071 — The laboratory's practice catalog, and a matcher that never picks among several

**Date:** 2026-10-05 · **Status:** accepted · **Roadmap:** Practice catalog #1  
**Supersedes:** ADR 0069 (the mock's Nomen edited row by row from the panel)  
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
   changes and removes. Exact duplicate abbreviations are refused. No
   revisions yet. `python -m scripts.seed_practices` does the same import
   from a file (`data/nomenclador_labdemo.csv`).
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
   2. the exact name;
   3. the same `spelling_key`;
   4. a single-word name written as an abbreviation («PSA», «TSH»);
   5. whole words: the text holds one practice's whole name and what is left
      over is a qualifier («hepatograma completo» → HEPATOGRAMA). Any other
      leftover may be a second study on the line («colesterol HDL LDL»), so
      it is not a match.

   Several practices at any step — different abbreviations — are
   `ambiguous`, and so is a text that only appears inside longer names
   («amilasa»). Rows sharing one abbreviation are one practice (the mock's
   synonym rows). `spelling_key` keeps Roman numerals as written.
   `check_practices` writes `status: "ambiguous"` and `candidates` on the
   practice; it is a critical finding like `unknown`, and the photo read
   hands off naming it (ADR 0070). In chat an ambiguous name gets no
   `did_you_mean` (a suggestion would pick one of the candidates).
5. `intake` deduplicates `Determinaciones` by the exact abbreviation (APB and
   APb are two lines).

## Consequences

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
