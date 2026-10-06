# ADR 0050 — Unknown or ambiguous insurer asks open, no shortlist

**Date:** 2026-09-21 · **Status:** accepted · **Amended by:** ADR 0078 (chat offers sheet rows as a WhatsApp list)  
**Amends:** ADR 0020 (coverage shortlist), ADR 0040 (unmatched FAQ derive),
ADR 0049 (shared prefix/acronym still yielded candidates)  
**Does not change:** Exact unique match, unique prefix (PAMI), particular
reply, retry budget of 3 for obra social, vision transcription.

## Context

A live OSFE photo derived (`insurer_unknown`) once fuzzy was gone: the sheet
has no OSFE row, so policy treated "named but unmatched" as a clerk matter.
The same turn would have shown a 2–3 row menu if the matcher had returned
candidates (shared OSDE acronyms). Both are worse than a mostrador asking
"¿cuál es tu obra social?" — the patient can say particular, correct OCR, or
name a row we do take. ADR 0020 had listed "insurer not in the sheet" as a
correct derive; the empty-photo path already asked.

## Decision

1. **No unique sheet row → `AskSlot(insurer, open)`.** Photo, chat, and
   insurer-only FAQ. No `Handoff(insurer_unknown)` on the first miss. Chat
   retries still cap at 3 (`MAX_ATTEMPTS["obra_social"]`), then derive.
2. **No shortlist.** `match_insurer` returns a unique `entry` or `None`.
   Shared acronym is a hit only when exactly one of those rows has that
   **name** ("OSDE" → the row named OSDE). `match_candidate` is deleted.
3. **FAQ.** Unmatched or ambiguous named insurer is an empty coverage payload
   (`coverage_verdict=unknown`: ask them to name it), not a derive. Practice-
   scoped FAQ runs only when the insurer already resolves uniquely.

## Consequences

- OSFE on a photo asks; it does not become OSDE and does not fetch a person.
- "¿Atienden OSFE?" stays in the thread and asks for a name we have.
- After three unresolved chat answers the existing `insurer_unknown` handoff
  still fires.
