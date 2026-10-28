# ADR 0077 — No study preparation until the laboratory gives a real source

**Date:** 2026-10-06 · **Status:** superseded by ADR 0108 (2026-10-28: the closings quote the laboratory's texts and questions are answered from them; a study without a text still goes to a person) · **Roadmap:** Open gaps — «No invented preparation»  
**Supersedes:** ADR 0022 (fasting as a number, strictest wins) and every closing «Para venir:» block since  
**Does not change:** hours, addresses, study days and turnaround in the closings (ADR 0055/0074)

## Context

Preparation (fasting hours, pre-analytic requirements) came from
`data/studies_mock.csv`: 24 rows written by Claude on 2026-08-22, never
reviewed by the laboratory, with the mock LabWin's abbreviations. Staging read
it because `STUDIES_SHEET_ID` was empty. The laboratory has not said where the
real information lives (a sheet, LabWin, something else), so the reader built
around a Google Sheet may not be the right shape either.

## Decision

1. Delete the mock CSV and everything that read it: `StudyEntry`, the studies
   sheet reader in `KnowledgeProvider` (`STUDIES_SHEET_ID`,
   `studies_file_path`), `app/services/preparation.py`, the `preparation`
   desk tool, and the «Para venir:» block in both closings.
2. A patient who asks how to prepare (fasting, instructions) is handed off to
   a person: the prompt says the bot does not have that information and must
   not answer from memory.

## Consequences

- Closings no longer mention fasting. A patient who needs to fast only learns
  it by asking (→ a person) or at the sede.
- When the laboratory defines the source, rebuild on it. ADR 0022's rule — an
  order's strictest fast wins, all-or-nothing when a study is unknown — is
  still the right behaviour and is in git history.
- Golden `preparation_question_hands_off`.
