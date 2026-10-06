# ADR 0073 — An operator picks the practice, and the bot resumes

**Date:** 2026-10-06 · **Status:** accepted · **Roadmap:** Practice catalog #2  
**Builds on:** ADR 0071 (ambiguous practices with candidates), ADR 0070 (order studies checked on read)  
**Amended by:** ADR 0079 (a line or a remembered study can be several practices)  
**Amends:** ADR 0071 (in chat a few candidates were the patient's choice), ADR 0035 (a HUMAN request stays closed), ADR 0065 (a handed-off case ends only in «Finalizar»)  
**Does not change:** the confirmation before the alta, report-only gates in production, what is sent to LabWin

## Context

With the laboratory's real nomenclator many common studies fit several
practices (Chagas: 10, Toxoplasmosis: 19) and the bot hands them off
(ADR 0071). Until now a handed-off request could only be finished by hand.
Mariano: every study, with an order or without one, is validated against
the nomenclator, and when more than one practice fits **an operator
decides** — one practice per line — and then **the bot resumes**: summary,
«¿Confirmás el alta?», alta. «Usar siempre esta» remembers the choice; any
operator may mark it.

## Decision

1. **Chat path (sin orden):** a study several practices fit is recorded on
   the form with its `candidates` (`Practice.candidates`), together with the
   other studies named, and the turn ends in the code's notice
   (`handoff_practices_to_review`, no «Leí la orden»). The patient is never
   asked to tell LabWin's variants apart (ADR 0071's up-to-three rule is
   gone). `lookup_coverage` answers it as known, `several_variants`, with a
   hint to record it rather than ask. A study that matches nothing still
   gets asked about, as before. What the operator chose for the request
   holds when the patient re-records the studies (it is matched like an
   alias), and `record_practices` says it replaces the list, so adding a
   study keeps the ones already recorded. The «Acercate a» closing lists
   each study by its nomenclator name, as the summary with an order already
   did («CHAGAS POR ELISA», not «chagas»).
2. **Dossier:** `practices_to_resolve` lists a handed-off request's lines
   still without a practice — from the order's gate report (photo) or the
   form's studies without abbreviation (chat). «Resolver prácticas» offers
   the candidates and a search over the Nomen the bot validates against
   (`GET /admin/conversations/{id}/nomen`), one practice per line, and
   «Usar siempre esta». A line no single practice covers («TSH-T3-T4») is
   loaded by hand and closed with «Finalizar».
3. **`POST /admin/conversations/{id}/practices`** (any operator; 409 unless
   the conversation is handed off and its latest request is HUMAN with every
   pending line chosen from Nomen): writes the abbreviation and Nomen name on
   the form's practice — the gates in `complete_request` match it exactly
   (`_with_chosen_practices`) — marks the order's report lines matched,
   stores the aliases, and reopens the request: HUMAN → COLLECTING,
   DERIVADO_HUMANO/CONTROLADO_POR_HUMANO → COLLECTING (a transition only this
   action takes), with `resume_note` on the form.
4. **The bot resumes on its own turn:** a form with `resume_note` triggers a
   turn without patient messages; the note reaches the model as an event and
   is cleared. **WhatsApp's 24-hour window:** the turn is scheduled only if
   the patient's last message is less than 24 h old; otherwise the request
   waits reopened and the note goes with the patient's next message. The
   panel says which.
5. **`practice_aliases`** (tenant, written name's `spelling_key`, exact
   abbreviation, Nomen name, operator): checked before every other matching
   rule, in every environment, while its abbreviation is in Nomen
   (`GateTables.aliases`, loaded with the LabWin tables). Listed and deleted
   (admin) under «Configuración → Prácticas → Nombres recordados».

## Amendment (2026-10-06): «Quitar» a line

An order can carry a line that names no study of its own: «UROCULTIVO»
over its parts RTO DE COLONIAS / TIPIFICACION / ANTIBIOGRAMA. The operator
had to pick a practice for every pending line, so the heading ended up as a
second copy of one of its parts or as a wrong practice.

- Each pending line in «Resolver prácticas» offers «Quitar» after its
  candidates, even when it has none. A removed line is not remembered
  («Usar siempre esta» is hidden for it).
- `POST …/practices` takes `removed` (the lines' `as_written`) next to
  `choices`; together they cover every pending line exactly once. 409 when
  nothing would be left on the request: that order is loaded by hand and
  closed with «Finalizar».
- The form keeps the line with `removed: true` (`practice_list()` leaves it
  out); the order's gate report marks it `status: "removed"` and drops its
  finding; the gates run again on the order without it, so it does not hand
  the request off a second time. The resume note tells the model which lines
  were removed.
- The summary and closings list each practice once, by abbreviation: two
  lines can resolve to the same one. The alta already sent each
  abbreviation once.

## Consequences

- The real catalog can be imported into staging once this is deployed:
  ambiguous studies no longer dead-end.
- An alias is per spelling key, so «chagas», «Chagas» and «chagaz» share
  it; a wrong one is deleted from the panel, and the next time the study
  derives again.
- The preparation sheet (`data/studies_mock.csv`) is still keyed by the
  mock's abbreviations; realigning it waits for the laboratory's answers on
  which variant each common study is.
