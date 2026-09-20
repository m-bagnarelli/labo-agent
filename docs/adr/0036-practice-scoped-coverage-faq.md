# ADR 0036 — Practice-scoped coverage FAQ

**Date:** 2026-09-20 · **Status:** accepted · **Amended by:** ADR 0040 (insurer-only
payload no longer quotes `conditions_text`)

## Context

A patient can ask whether a **specific study** is covered by their insurer
("Necesito hacerme un ADN" → "¿Me lo cubre OSDE?"). Answering with the full
`conditions_text` blob dumps every conditioned practice and administrative
lines the patient did not ask for, and invites the LLM to summarize coverage
yes/no — both violate AGENTS.md principles 1 and 4.

## Decision

When `decide()` handles `AnswerFaq(kind="coverage")` and both a named practice
(turn entities, request slot, or scratchpad) **and** an insurer mention are
present:

1. Resolve insurer and practice with the existing validators (`resolve_insurer`,
   `match_practices` / Nomen) — no new sheet columns.
2. Parse the curated `conditions_text` deterministically
   (`services/coverage_practice.py`): conditioned list lines vs a
   `cobertura completa` preamble.
3. Emit one of:
   - `AnswerFaq` with `scope: "practice"` and `verdict: covered | conditioned`
     plus optional verbatim `excerpt` (conditioned only);
   - `Handoff` when insurer, practice, or the blob cannot be interpreted —
     never invent sí/no.

Insurer-only questions ("¿trabajan con OSDE?") keep the existing payload
(`name` + full `conditions_text`). `render()` formats locked copy; Haiku does
not phrase coverage verdicts.

## Consequences

- Practice FAQ is code-disposed end to end; the sheet text is cited verbatim
  only for the matched conditioned line.
- Ambiguous or non-list `conditions_text` fails closed to `DERIVADO_HUMANO`.
- `AnswerFaq` coverage payload gains an optional practice-scoped shape; boot
  gate unchanged (`Handoff` already declared).
