# ADR 0032 — Validators + scratchpad: a fact said once is never asked again

**Date:** 2026-09-19 · **Status:** accepted · **Phase 2 of the mostrador redesign**

## Context

ADR 0030 made every patient text turn readable: one Haiku call returns a
`TurnProposal` with the entities the message carries. It then threw them away.
The entities were logged and nothing merged them into anything, which is
exactly what the roadmap line for increment 1 said was still missing.

Meanwhile the flow kept asking for things it had already been told. The sede a
patient names on their way in is heard only by `_decide_sede_text`, and only
while the conversation is in `ELIGIENDO_SEDE`; the document they type before
the photo arrives is heard by nobody. Three of the four reference conversations
in the mostrador plan fail on exactly this, and the phase 3 replay counts it:
six re-asked slots across four fixtures before this change.

Three smaller things came due at the same time:

- The photo's OCR and the chat disagree about the document number, and nothing
  said which wins.
- A document typed in `PIDIENDO_DATOS` was used for the LabWin lookup and then
  dropped: `_after_dni` never wrote `order_document_number` to the context. A
  sede-only correction re-asked a DNI the patient had already given, and the
  write fell back to whatever the photo said. Found by the phase 3 replay
  (ADR 0031), fixed here because this is the phase that owns the precedence.
- The confirmation reached in the same turn as the photo listed no practices:
  it read the order back from the database, and `_apply_decision` writes that
  row *after* the decision is made. Rare before, the normal case now.

## Decision

**1. `app/services/validators.py`: claims become facts, or nothing.** Pure
functions, no I/O, no model: `validate_dni`, `resolve_sede`, `resolve_insurer`,
`match_practices`. Each takes what the interpreter read (plus the raw text, or
the tenant's sedes, or the sheet rows) and returns a value or nothing. Nothing
is approximated: two sedes named in one breath is `AMBIGUOUS`, an insurer that
matches three rows is None, a study the nomenclator does not know comes back
unmatched.

`validate_dni` is stricter than the `_extract_dni` that reads an *answer* to
"¿me pasás tu DNI?" — 7–8 digits rather than 6–9, and vetoed by the words
around it ("tel", "celu", "credencial", "afiliado", "socio", "hs"). It reads
every turn, including turns about phone numbers and opening hours, so it only
accepts the shape that can only be a document. The cue nearest the number wins,
which is what keeps "mi credencial es 40123456 y mi DNI es 30111222" readable
as one document and one non-document.

`match_practices` reuses the nomenclator matcher the photo gates already use
(`services/gates.match_nomen`, made public for it) so a study named out loud
and a study read off paper cannot resolve differently. It has no caller yet:
the sin-orden write is phase 5. It ships here because it belongs with the other
validators and because phase 5 must not be tempted to write a second matcher.

**2. `app/domain/scratchpad.py`: the paper, versioned, in
`context["scratchpad"]`.** Six fields (sede, dni, insurer, has_order,
particular, practices), each `{value, source, at}`. `source` is `stated`,
`inferred` or `from_order`, and it is the only thing that decides what may
overwrite what — in one function, `_outranks`, rather than at each branch:

| Field | Order of authority |
|---|---|
| practices | `from_order` > `stated` > `inferred` |
| everything else | `stated` > `from_order` > `inferred` |

That table is the approved precedence (propuesta §3.5): the typed DNI beats
handwriting OCR, how the patient pays today beats whoever signed the paper, and
the order is authoritative about what is being done — "solo la glucemia" is a
conversation for the mostrador, not an edit to the alta. Equal sources
overwrite (a patient restating their sede is changing their mind);
`correction=True` overwrites anything, which is the one way a weaker source
replaces a stronger one.

`v1` is a literal in the model. A blob a future deploy cannot read comes back
as an empty scratchpad with a `scratchpad.unreadable` log line: the cost is one
question asked again, which is what happened before this existed.

**3. Capture on every text turn, `stated` vs `inferred` by where it appeared.**
`_capture_turn` runs between `_maybe_interpret_turn` and `_decide`, and its
writes reach `_decide` through `context` and the database through the
decision's `context_updates` — including when the decision derives, because the
operator reading the dossier is exactly who needs them.

A fact is `stated` when the patient answered the question on the table
(the state says which), corrected something, or said it outside a question of
their own. It is `inferred` when it turned up inside a FAQ ("¿hasta qué hora en
Wilde?" says where they are looking, not where they will come) or when nobody
read the turn and all we have is a keyword in the raw text.

Not captured: non-text turns (the photo has its own path), `IN_FLIGHT_STATES`
(nothing is interpreted there, and the extraction outcome carries an older
context snapshot that would overwrite it), and injection attempts — ADR 0008
keeps those away from every model, and text written to change our behaviour is
not the patient telling us about themselves either. The whole capture is
wrapped: a failure costs a question, never the turn.

The raw text is read on its own **only when there is no proposal at all**. When
a model read the turn and saw no sede, scanning the words behind its back buys
false positives, and a false sede is a patient sent to the wrong branch. For
the DNI the raw text is always used, but as *evidence against* the candidate,
never as a second source.

**4. `inferred` is confirmed with a yes/no; `stated` skips the question.**
`_advance_flow` and `_route_extraction` consult the scratchpad before asking
for coverage, sede or DNI. A `stated` fact fills the slot silently. An
`inferred` one fills it and asks "¿Te anoto en Wilde, que me mencionaste?" —
in the state that would have asked openly (`ELIGIENDO_SEDE`, `PIDIENDO_DATOS`,
`VERIFICANDO_COBERTURA`), with the pending value in `context["pending_confirm"]`.
A `sí` accepts and promotes the fact to `stated`, a `no` forgets it and asks
openly, and naming another value replaces it through the matching that was
always there. **No new FSM states and no new router edges** — the ADR 0017 boot
gate passes untouched.

The copy says "que me mencionaste", not the plan's "como me preguntaste":
mentioning is true whether they asked or the interpreter was down, asking is
not.

**5. Two bugs on the path, fixed here.** `_after_dni` now persists
`order_document_number`, and `_advance_flow`/`_after_dni` accept the extraction
the caller already holds so the confirmation lists the practices on the turn
the photo is read. Both are pre-existing; both are on this phase's path and
both get worse with it (the fast path to confirmation is now the common one).

**6. `/reset` already cleared it.** `reset_conversation` sets `context = {}`,
which takes the scratchpad with it; the comment there now says so, so a future
selective reset cannot silently keep the paper.

## Consequences

- One more thing to reason about when a question is *not* asked. `scratchpad.captured`
  logs which fields changed and their sources — never the values (same PHI rule
  as `TurnProposal.masked_fields`), so the log answers "why did it skip the
  sede question" without carrying a DNI.
- A wrong `inferred` costs one yes/no. A wrong `stated` skips a question and
  shows the wrong sede at the confirmation, where the patient can correct it —
  which is why the confirmation showing sede and DNI (phase 4) matters more now
  than it did when it was approved.
- `_decide` grew a second optional argument (`capture`). Only one branch reads
  it: "mejor en Quilmes" on the confirmation is a correction, and applying it
  needs to know the sede arrived *this* turn rather than on Tuesday.
- Correcting a field now forgets it. The first cut only cleared the context
  key, so the chain read the sede straight back off the paper and drove into
  an undeclared transition — the patient asked to fix their sede and got a
  handoff. The replay caught it before a human did.
- `match_practices` is dead code until phase 5, on purpose.
- The replay brain (`scripts/replay/brain_today.py`) calls `_capture_turn` in
  `handle()`'s order, and the fixtures gained an interpreter cache
  (`fixtures/proposals_reference.json`) plus a fourth conversation. Without the
  cache `--llm off` returns a neutral proposal with no entities, and the tool
  would report that this phase changed nothing.
- No new dependency, no new env var, no schema migration. `context` is JSONB
  and this is one more key in it; `docs/database.md` documents it.

## Alternatives considered

**Write the entities straight into `order_sede_id` / `order_document_number`
and skip the scratchpad.** Rejected: those keys mean "this request's sede", and
a sede mentioned in a FAQ is not that. Without a source per fact there is no
honest way to tell what may be skipped from what must be confirmed, and no way
for phase 5 to migrate the paper into `requests.slots` with its provenance
intact.

**A new FSM state for the yes/no.** Rejected explicitly by the plan, and it
would be the third time this project adds a state for a question variant
(ADR 0019 split one for the opposite reason). The existing question states
already mean "waiting for this slot"; what changed is the shape of the
question, which is copy plus one context key.

**Trust the interpreter's `dni_candidate` on its own.** Rejected: the model is
told not to hand over a phone number, and it mostly will not, but "mostly" is
not a property a document number may have. The candidate says *which* number
the patient offered; whether it is a document is decided by code reading the
same sentence.

**Scan the raw text for entities even when the interpreter did read the turn.**
Rejected: it doubles the false-positive rate for the one case the interpreter
already handles, and disagreements between the two readings have no principled
resolution. The raw text stays as the DNI veto and as the fallback when there
was no reading at all.

**Derive immediately when the scratchpad says `particular` and the order names
no insurer.** Kept, but only for a `stated` fact — it is the same outcome as
answering "particular" to the question, minus the question. An `inferred`
particular still gets asked openly: a handoff is unrecoverable, and ADR 0030's
reasoning about not spending the worst outcome on the least certain input holds
here too.
