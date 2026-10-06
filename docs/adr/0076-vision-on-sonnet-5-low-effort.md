# ADR 0076 — Order reading on Sonnet 5 at low effort

**Date:** 2026-10-05 · **Status:** accepted · **Roadmap:** Open gaps — «Marked and run-on studies»  
**Supersedes:** the stack note «visión `claude-sonnet-4-5` hasta pedido explícito de migrar» (Mariano asked to migrate)  
**Does not change:** the extraction schema and pipeline, unreadable → another photo, studies checked on read (ADR 0070)

## Context

New rules in the extraction prompt (2026-10-05) make vision read only the
marked rows of pre-printed checklists, add handwritten studies as their own
entries, and split studies written as running text. On `claude-sonnet-4-5` the
rules helped but left errors on three real orders: two unmarked rows read as
marked on a checklist with crosses (Hemograma, Uricemia — confirmed unmarked by
the laboratory) and merges in run-on text («Hemograma eritro», «tsh t4 i»).

Measured on four orders (a plain printed list, crosses, filled circles, run-on
text), same prompt, one read each:

| Config | US$ per order | Mean latency | Tokens in / out |
|---|---|---|---|
| `claude-sonnet-4-5` | 0.017 | 7.6 s | 4,200 / 300 |
| `claude-sonnet-5`, default effort | 0.028 | 15.8 s (27 s max) | 6,200 / 1,500 |
| `claude-sonnet-5`, effort low | 0.016 | 4.3 s | 6,200 / 390 |

Sonnet 5 read the crosses correctly and split the run-on text. Default effort
thought about four times longer without reading better, and once ran past
`max_tokens` 2048 (the read failed twice).

## Decision

1. Vision runs on `claude-sonnet-5` with `output_config.effort = "low"`
   (`vision_model`, `vision_effort` in settings; `vision_effort` empty sends
   no effort, for models that reject it).
2. `vision_max_tokens` goes from 2048 to 4096: low effort stayed under ~600
   output tokens, and the margin covers a longer think instead of a failed read.

## Consequences

- Same cost per order as before, about half the latency.
- Sonnet 5 splits a printed line like «Colesterol total / LDL / HDL /
  Triglicéridos» into four studies; 4.5 kept it as one. Both match the mock's
  Nomen; on the laboratory's LabWin it may mean four practices instead of a
  lipid profile — to confirm with the laboratory.
- Re-measure if the prompt grows or the effort changes: the table above is one
  read per order, not a calibration set.
