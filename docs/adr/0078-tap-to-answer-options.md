# ADR 0078 — Options the patient answers with a tap

**Date:** 2026-10-06 · **Status:** accepted · **Roadmap:** Open gaps — «Tap-to-answer options»  
**Amends:** ADR 0050 (no shortlist of insurers), ADR 0051 (an insurer with no sheet row is a flat «no trabajamos»)  
**Does not change:** `match_insurer` (exact, unique prefix, name + plan) and everything that uses it (photo read, gates, the panel's «Probar»); the confirmation guard (`confirm_order` still needs a READY form, a reply after the summary and an unchanged fingerprint); one question per message  
**Amended by ADR 0109 (2026-12-17):** the summary, its «Sí, confirmo» / «Quiero cambiar algo» buttons and the `confirm_order` guard (§2's `old_summary_tapped`, §6, the 2026-10-21 amendment's `change_requested`) are removed; there is no summary to confirm.

## Context

A staging conversation asked «¿atienden por la obra social de farmacéuticos?»
and got «No, tampoco trabajamos con la obra social de farmacéuticos.» The
sheet has ASOCIACION MUTUAL FARMACEUTICOS FLORENTINO AMEGHINO (two plans):
patients name an insurer by its people («pasteleros», «farmacéuticos»), not
by the sheet name, and `match_insurer` only matches names, acronyms and
prefixes. Every such miss was a false «no».

ADR 0050 had dropped insurer shortlists because the old fuzzy matcher put
wrong rows on them (OSFE → OSDE) and the model then chose. Mariano asked for
options to be a WhatsApp selector the patient taps, not text to type, for
coverage and also for the other closed questions: has an order or not, the
sede, and «¿Confirmás el alta?».

## Decision

1. **Options come from code, the question from the model.** `Choices`
   (`services/desk/choices.py`) holds options as `{reply, title,
   description}`. The engine attaches them to the reply; the outbox sends
   reply buttons (≤3 options, titles ≤20, body ≤1024) or a list (≤10 rows),
   per Meta's limits (`WhatsAppProvider.send_options`).
2. **A tap is text.** Each option's id is the exact text it stands for (the
   sheet name, the sede name, «Sí, confirmo»). `parse_webhook` turns a
   `button_reply` / `list_reply` into a `text` message with that text, so a
   turn reads it as typed and nothing is stored about what was offered. An
   old tap later on is just a message — except «Sí, confirmo»: the tap's
   `context.id` is stored (`messages.reply_to_wa_id`), and `confirm_order`
   refuses a tap on a summary other than the latest one sent (found by «¿Confirmás
   el alta?», with buttons or as plain text) — `old_summary_tapped`; the
   model asks about the latest. A typed «sí» is unchanged. Not covered: a
   tap in the seconds a re-summary is still queued (not in the thread yet).
3. **Coverage.** `insurer_candidates` (separate from `match_insurer`, chat
   only) returns the sheet rows whose name or acronym holds every word the
   patient wrote, spelling aside, after dropping «obra social», «prepaga»
   and articles. When `match_insurer` has no unique row, `lookup_coverage`
   and `record_field(insurer)` offer those rows — or the rows sharing a
   name — as a list with «Ninguna de estas» last. Never a match by itself:
   the patient picks. More than nine rows: ask for the name and plan, open.
4. **Soft no.** No row at all: the model says it does not find that name
   among the insurers the lab works with, asks how the credential names it,
   and offers paying as particular. It never asserts «no trabajamos».
5. **Closed questions.** The model calls `ask(has_order | sede)` with the
   question it writes; the engine adds «Tengo orden» / «Sin orden» or one
   button per sede. With the question already written, `ask` ends the turn
   (no extra model step); called before the question, the next step writes
   it and the buttons go under it. If another call in its step failed, the
   buttons are dropped and the model sees the error. Without `ask` (the
   model forgets it), code reads the reply's closing question: if it names
   «orden» while `has_order` is missing, or «sede» while `sede_id` is, and
   only one of them, it gets that field's buttons (`_asked_field`).
6. **Confirmation.** The code-owned summary always carries «Sí, confirmo» /
   «Quiero cambiar algo». The tap is a patient message after the summary;
   the model still calls `confirm_order` and the guard is unchanged.
7. **The thread keeps what was shown.** The stored outbound is the text
   plus `[Opciones: a | b | c]`, which the panel shows and the model reads
   back (the prompt says never to write it). If Meta refuses an interactive
   message for good, the options go as a bulleted plain text.

## Amendment (2026-10-23): an insurer with no sheet row is a no again

The soft no («no la encuentro… ¿cómo figura en tu credencial? Si no, particular») read as
hesitation, and the second ask rarely helped: on staging a patient asked «¿atienden por
osecac?» and was asked how it reads on the credential, though `dralorenzatti`'s sheet is
the laboratory's whole list (Mariano, 2026-10-23). The sheet is each laboratory's complete
list of what it takes, so an insurer no step of `chat_insurer` finds is one it does not
take: the bot says «no trabajamos con …», naming it as written, and offers particular,
without asking for the credential's name. «Ninguna de estas» on a list gets the same
answer. ADR 0051's flat no holds again; the list (§1) and `too_many` (name and plan) are
unchanged, and an order photo whose read insurer has no row still asks which coverage
the patient uses, since vision can misread one (ADR 0049).

Cost: a misspelling of an insurer the laboratory takes gets a no; naming what was written
lets the patient see it and write it again. Golden `insurer_not_in_the_sheet_is_a_soft_no`
became `insurer_not_in_the_sheet_is_a_no` (expects «no trabajamos» and no «credencial»);
`insurer_rejected` also excludes «credencial».

## Amendment (2026-10-06): rivals of a match by name

Staging: «empleados de farmacia» is ADEF's exact name and settled on it, but
FATFA (OBRA SOCIAL PERSONAL DE FARMACIA) is as likely. In the chat, a match
by name, prefix or plan — and a candidate list — is extended by
`rival_entries`: the rows holding the query's rarest word in the sheet
(«farmacia» is in 2 rows, «empleados» in 4, «personal» in 23). No rivals
when the patient typed an acronym, when that word is only in the matched
rows, or when it is in more than 3 rows (it tells nothing apart). With
rivals the patient gets the list, the match first. A tap is stored as type
`tap` (read as text) and a tapped name is never offered again. On the
staging sheet, 8 of 87 exact names get rivals, all plausible (ADEF/FATFA,
the two «jerárquico» rows, SADAIC, OPDEA…). The photo read still settles
on `match_insurer` alone.

## Amendment (2026-10-21): «Quiero cambiar algo» blocks the confirmation in its burst
The audit of 2026-10-21 (H10) found that the only code-side check on the
patient's answer to the summary was §2's: a «Sí, confirmo» tap on an older
summary. A «Quiero cambiar algo» tap was a message after the summary like
any other, so if the model called `confirm_order` next to it (the patient
tapped it and wrote «no, está bien así») the alta went through. The
confirmation is the one write whose final trigger the model holds
(principle 1), so code now refuses it when the patient said no by tap.

`confirm_order` returns `change_requested` (hint: ask what to change) when
the unhandled burst holds a «Quiero cambiar algo» tap (`choices.CHANGE`,
type `tap`) whose `context.id` is the latest summary, or is missing, or when
no summary id is known — the cases where it cannot be told apart from the
latest. It runs after the fingerprint check, so a tap plus a new value gets
`form_changed` (show the new summary) first. A tap of it on a provably older
summary passes, mirroring §2. The guard is scoped to the tap's own
burst: once the model has asked what to change, a «no, nada, confirmo» in
the next turn confirms. A typed «quiero cambiar algo» or «sí» is unchanged:
free text stays the model's to judge (ADR 0061); requiring a tap or a fixed
yes is a product decision left open. So §6 («the guard is unchanged») and
this ADR's «Does not change» line no longer hold for this one check.
Golden `change_tap_with_a_yes_does_not_write`, `change_tap_then_yes_writes`.

## Consequences

- «farmacéuticos» → a list of the two AMFFA plans; «pasteleros» (no row) →
  «no la encuentro… ¿cómo figura en tu credencial? Si no, particular» (since 2026-10-23: «no trabajamos con …» and particular).
- One more tool (`ask`). If the model forgets it, the patient types, as before.
- Golden: `Tap` drives a tap through the real webhook parser; `Expect.offered`
  checks what was offered. New scenarios `insurer_by_its_people_offers_a_list`,
  `insurer_not_in_the_sheet_is_a_soft_no`, `taps_through_an_order`;
  `insurer_rejected` now also expects «particular»; with the amendment,
  `insurer_named_exactly_still_lists_its_rivals`.
- Closed (2026-10-06, §2): a tap on an older summary's «Sí, confirmo» confirmed the current
  summary. Telling them apart needs the tapped message's `context.id`
  stored and compared, a schema change left for later.
- The panel's «Probar» and the bot read the same verdict, `chat_insurer`
  (settled / list / too many / none), so the panel shows what the bot does.
- Candidates were checked only against the mock's ObraSoc (seeded from the
  sheet); the staging sheet may name rows differently.
