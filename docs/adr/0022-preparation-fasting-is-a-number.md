# ADR 0022 — Telling the patient how to come, and why fasting is a number

> **Superseded by [ADR 0077](0077-no-preparation-until-a-real-source.md) (2026-10-06):** the mock studies CSV and the preparation feature were removed until the laboratory gives a real source.

**Date:** 2026-08-22 · **Status:** accepted

## Context

A patient asked "¿tengo que ir en ayunas?" and the agent answered "eso depende
de qué estudios tenés en la orden… confirmalo con tu médico". It had the order
extracted in front of it, and `KnowledgeProvider.get_study` — which reads
preanalytic requirements — **was called from nowhere** (roadmap T4). The sheet
was parsed and cached for no one.

It is the most predictable question a laboratory gets, the patient asked it
unprompted, and the answer was a deflection.

Running the mapping over the real Bristol order first showed why building it
naively would have been worse than the deflection: **2 of 7** practices
resolved, and the one that did not was the lipid panel — the study that needs
the *longest* fast. The agent would have confidently said "8 horas".

## Decisions

**1. Preparation is stated in the closing**, assembled by code and quoted from
the sheet. The model never writes preparation instructions (AGENTS.md principle 4).

**2. All or nothing.** If a single practice does not resolve, the agent says
nothing about preparation. A partial answer reads as complete, and the study it
omits may be the one needing the longest fast.

**3. Fasting is a number in the sheet, not prose.** New `fasting_hours` column;
`preanalytic_requirements` keeps everything that is not fasting.

This is the load-bearing decision. An order mixes studies and their
preparations do not concatenate: Bristol's order carries a hemogram (none), a
glucose (8h) and a lipid panel (12h). Printed as three sentences the patient
reads "no requiere ayuno" and acts on it. As a number, the **strictest wins,
decided by code**:

```
Para estos estudios:
• Tenés que venir con *12 horas de ayuno*.
• Podés tomar agua.
• Sin alcohol 72 hs antes.
```

**4. Overlapping non-fasting instructions collapse two ways**, for the same
reason at a smaller scale. Sentences are grouped by their text with the digits
removed, and the largest number in each group wins ("sin alcohol 24 hs" loses
to "sin alcohol 72 hs"); then any sentence another already contains is dropped
("primera orina… en frasco estéril" loses to the same phrase plus "comprado en
farmacia").

**5. `services/preparation.py` is pure.** The caller resolves the studies; this
only turns them into the sentence the patient reads.

## Consequences

- **`data/studies_mock.csv` was written by Claude and is not validated.** It
  went from 13 to 24 rows to cover a real order. The
  `preanalytic_requirements` column is what a patient reads before having blood
  drawn; fasting times and restrictions vary between laboratories and methods.
  `data/README.md` carries the warning, and **a biochemist has to read it row by
  row before any of it reaches a patient**. Mariano was told and asked for it
  anyway, to unblock testing (2026-08-22).
- The file is a fallback: the moment `STUDIES_SHEET_ID` is set, the sheet wins
  and this file stops being read. The sheet needs the same five columns, and
  `fasting_hours` is new — the laboratory has to fill it.
- The lookup is best-effort: any failure returns `None` and the closing simply
  omits preparation.
- Only the closing speaks. A patient asking about fasting *later*, in general
  chat, still gets the deflection — the requirements are not in the
  conversational prompt. Worth doing next.
