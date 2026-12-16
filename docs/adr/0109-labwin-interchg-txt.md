# ADR 0109 — LabWin integration through the InterChg TXT; the Cloud API is dropped

**Date:** 2026-12-16 · **Status:** accepted
**Supersedes:** ADR 0012, 0013, 0018, 0021, 0023, 0094, 0101, 0102 (the LabWin API, its mock and its write path) ·
**Amends:** ADR 0100 (preingreso is now every laboratory's flow), 0003, 0060, 0071, 0095 ·
**Does not change:** the conversation (tools engine, ADR 0061), the gates during the conversation, the Finalizar outcomes
(ADR 0065)

## Context

The agent was built to load each order in LabWin through its Cloud REST API (`POST /Pacientes`), with `mock_labwin` as
staging's LabWin. Small laboratories, `dralorenzatti` included, do not buy that module, so the API is not a production
path. What every LabWin installation does have is its interchange file, «LabWin 3.65 - InterChg»: the TXT laboratories
already use to move intakes between their own sedes (Wilde → Don Bosco). LabWin imports it and creates the intake.

The format was inferred from one real export (88 orders, 815 practices; it reached us re-encoded, so its bytes are not
evidence of the encoding):

- a `;` comment header: `; LabWin 3.65 - InterChg`, `;M` lines with the laboratory's data, `;D dd-mm-yyyy|HH:MM` (from),
  `;H dd-mm-yyyy|HH:MM` (to), `;T P`, `;S 5` (meaning unknown, copied as is);
- `[Pacientes]` and `[Determinaciones]`, each followed by its column list (76 and 20 names), then `[Data]`;
- per order a `P` record (76 fields), a `D` record per practice (20 fields) and an optional `C` comment whose line breaks
  are the literal `{CrLf}`; an order from another sede is numbered `<suc>-<num>` with `Sucursal=<suc>`, its `D` records
  carry the bare number.

## Decision

1. **The way out of an order is the InterChg TXT.** labo-agent writes the file; an operator downloads it from the panel
   and the laboratory imports it. Nothing is sent anywhere automatically. Results coming back by TXT are a later phase
   (no sample yet).

2. **Everything about the LabWin API goes.** The client (`app/providers/labwin.py`), `mock_labwin`, its Railway service
   config, `has_labwin_api`, `WRITES_PAUSED`, the sedes' `labwin_base_url` and `LABWIN_TOKEN_*`, and the API write branch.
   There is one way out, so there is no sink interface with a second implementation. Every laboratory takes today's
   preingreso flow (ADR 0100, as amended 2026-10-26): no summary to confirm, the preingreso closing, the case in «Para
   cargar en LabWin» (Mariano, 2026-12-16). The gate tables come from Postgres for every laboratory.

3. **A pure generator.** `app/domain/labwin_txt.py` turns orders into bytes, no I/O: Latin-1 by default (the encoding is
   per laboratory), CRLF, `;`/CR/LF removed from every field so the field count never changes, characters Latin-1 lacks
   mapped to their closest form (’ → ') or dropped (emoji). Every value we do not have sits in one defaults table per
   record type, taken from the export's orders that arrived from another sede through this same file.

4. **Codes are never guessed.** A practice without the laboratory's LabWin abbreviation, an insurer without its LabWin code
   (a particular order needs the laboratory's particular code) or an order without practices is held: it does not go in
   the file, it is marked for a person with the reason, and it goes out once the mapping exists.

5. **We number the protocol, configurable per laboratory** until the laboratory decides: `sucursal_virtual` (a sede
   dedicated to labo-agent: `<suc>-<seq>`) or `rango_reservado` (a sequence from a base number). The sequence is a
   Postgres counter row advanced with `UPDATE … RETURNING` in the export's transaction, and a unique constraint on the
   number backs it, so a protocol never repeats, concurrent exports included. Our order id always goes in
   `IDOtroSistema`.

6. **The operator generates the file.** A confirmed order is queued for export. «Generar archivo» in the panel takes the
   sede's queued orders, numbers them, writes the TXT to the S3-compatible bucket and records which order went in which
   file, so no order is exported twice; `;D`/`;H` are the batch's first and last order. The panel lists the files for
   download.

## Consequences

- A laboratory goes live with no LabWin module and no network path into its LabWin.
- Staging no longer has a LabWin to write to; `mock_labwin`'s Railway service is idle until it is removed by hand.
- The golden harness no longer expects a `success` write.
- Open until the laboratory answers: the meaning of `;T`/`;S`, the `Sexo` codes (0–5 seen), the numbering strategy,
  Latin-1 against UTF-8, the defaults (`Importado`, `TrajoMuestra`, `Origen`, `Operador`, `EnviarWhatsApp`), whether the
  `VALI` practice every order carried must be added, the particular `Mutual` code, how to split surname and given names
  (the order photo gives one name), and the results TXT.
