# ADR 0045 — One slot libretto; `compute_needed` asks next

**Date:** 2026-09-21 · **Status:** accepted  
**Amends:** ADR 0033 (`decide()` is policy), ADR 0034 (`requests` is the paper)  
**Does not change:** Dialogue acts, FSM table, LabWin writes, gates, Jev (still shadow).

## Context

`decide()` in `app/services/turn.py` was one ~1.8k-line `_Decide` class. Three
routers overlapped: conversation state, `pending_question`, and
`RequestForm.compute_needed`. Each slot (DNI, sede, insurer, practices,
confirm, correction, photo retake) copied the same ask → FAQ interleave →
retry → handoff libretto. That made the policy look like an if-labyrinth
without changing what the desk is allowed to do.

## Decision

**1. One libretto.** `_answer_inferred` (yes/no on a pending inferred value)
and `_retry_slot` (FAQ interleave, else another attempt, else handoff) are
the only retry machines. DNI, sede, insurer candidates, unmatched practices,
unclear confirmation, unresolved correction, and unreadable photo all call
them. Caps stay in `MAX_ATTEMPTS` (ADR 0020). Photo retake skips FAQ: the
turn is an extraction outcome, not patient text. «No tengo orden» while
asking for a study still interleaves without spending a practice attempt.

**2. Two roles, not three brains.** This utterance answers the slot on the
table (`pending_confirm`, insurer shortlist, or `pending_question`). When
nothing is on the table, opportunistic fills run, then `_advance_flow` asks
the first hole in `compute_needed` (practices → insurer → sede → DNI →
confirm). The same line is never re-parsed as the next hole. Inbound still
writes `pending_question` so a fact heard as the answer to that question is
`stated`, not `inferred`.

**3. Split the file, not the chooser.** `decide()` remains the only public
policy entry. Paper types live in `turn_types`; parsers in `turn_parse`;
FAQ acts in `turn_faq`; collecting/slots/chain in `turn_slots`; coverage
settlement in `turn_coverage`. `_Decide` mixes those in. No LangGraph, no
LLM router.

## Consequences

- Acts, `ALLOWED_ACTS`, and compose-from-brief (ADR 0043/0044) are unchanged.
- Replay metrics import DNI/sede parsers from `turn_parse`.
- Archify maps and `docs/architecture.md` name this split; they do not
  replace `decide()`.
