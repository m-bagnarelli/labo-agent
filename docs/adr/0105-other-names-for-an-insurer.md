# ADR 0105 — Other names for an insurer

**Date:** 2026-10-26 · **Status:** accepted (implemented)
**Builds on:** ADR 0067 (coverage in Postgres), ADR 0078 (a list to pick an insurer from)

## Context

The biochemist, 2026-10-24: «Emeca, Ayuda Médica, UCMQ y Unidad Coronaria es la misma empresa con distinto nombre, es
decir, son sinonimos. Ahora bien, aquellos pacientes que ya tienen Unidad Coronaria, pueden pagar un plus para tener
"Metodo". [...] muchas veces la orden dice UCMQ u Unidad Coronaria pero el paciente tiene Metodo, por lo que siempre
deberiamos consultarle al paciente si tiene o no Metodo.»

A coverage row had one name and one acronym. On 2026-10-26 the bot answered «no trabajamos con …» for UCMQ, Emeca and
Ayuda Médica. An order photo reading «Unidad Coronaria» settled a row without asking about Método. A photo naming
something several rows answer to (`match_insurer` candidates) told the model the insurer «no figura entre las
coberturas», which was false.

Two places for the other names were weighed: a new column, or «Sigla». Mariano chose «Sigla» (2026-10-26). For
matching, another name behaves exactly like an acronym. Reusing the column needs no migration, and the sheets
already imported keep working.

## Decision

1. **«Sigla» holds several names separated by commas** (`CoverageEntry.acronyms`; a semicolon also separates). The
   panel calls the field «Sigla u otros nombres», and an import also accepts that header and «Otros nombres».
2. **Each name is an acronym everywhere the bot matches an insurer**: exact match, prefix, name plus plan
   («UCMQ 210»), the words a list is built from, and «typing an acronym is precise» (no rivals). The panel's
   warnings check each name on its own (`shared_acronym`, a query that got worse).
3. **Two rows that share the names are a list.** `dralorenzatti` gets «UNIDAD CORONARIA (MÉTODO)» with «MÉTODO,
   UNIDAD CORONARIA, UCMQ, EMECA, AYUDA MÉDICA» and a row without Método with the same names minus «MÉTODO». Any
   shared name offers both rows, and picking one is the patient saying whether they have Método; «Método» alone
   names its row. A list row's title is the first name in «Sigla» when it fits, as it was for the one acronym, so
   the two rows read «MÉTODO» and «UNIDAD CORONARIA». The order of the names is the laboratory's way to set the
   title.
4. **An order photo that names several rows asks with the list.** The order-read note gives the rows and tells the
   model to call `record_field` with what the order says, which offers the list. It no longer says «no figura».
   A photo naming one row records it as before.

## Consequences

- `acronym` stays `String(64)`: four or five names fit; more would need the column widened.
- What the row without Método covers is still open with the biochemist (`q-re-uc-sin-metodo`). Until she answers,
  it has no conditions, so copays are the desk's, as for any insurer.
