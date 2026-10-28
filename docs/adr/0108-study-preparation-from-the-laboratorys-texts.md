# ADR 0108 — Study preparation from the laboratory's own texts

**Date:** 2026-10-28 · **Status:** accepted (amended 2026-10-28: questions are answered from the texts)
**Supersedes:** ADR 0077 in part (the closings say the preparation again; decision 2 stays for questions)
**Builds on:** ADR 0096/0097 (prices: a panel list, practices from the catalog, pending rows never quoted), principle 4

## Context

ADR 0077 removed preparation until the laboratory gave a real source. On 2026-10-28 the biochemist sent eleven texts
(Word files): flujo vaginal, micológico de pies, orina de 24 horas, parasitológico seriado and test de Graham, PSA,
sangre oculta en materia fecal, urocultivo, ácido vainillín mandélico, calcemia/calciuria, coprocultivo and exudado
uretral. They are prose to hand the patient, not data: only PSA (8 h) and calcemia (8–12 h) state a fast, and there is
still no general fasting rule (`q-re-ayuno`, assumption 3). Several overlap and would contradict each other on one
study: 24 h urine starts at 7:00, VMA at 8:00 after a four-day diet, calciuria after a two-day calcium-free diet.

## Decision

1. **A preparation is a title, the laboratory's text and the practices it applies to**, per laboratory
   (`study_preparations`). The text is quoted as written (principle 4): code adds the title in bold and nothing else.
2. **One practice belongs to at most one preparation**, checked under a per-tenant lock, so an order can never carry
   two protocols for one study. A preparation with no practices is pending: listed in the panel, never sent — the
   same rule as a price still to map (ADR 0097). That holds every gap: a text cut off (coprocultivo), one that is
   conditional (micológico, «si la zona afectada se encuentra en los pies») or combined (calcemia then calciuria).
3. **The closing ends with them.** The registered, preingreso and walk-in closings append «Indicaciones del
   laboratorio:» and the preparation of each study of the order that has one, each text once, in the order's order
   (a walk-in puts it after the particular price). A study without one adds nothing; a hand-off says nothing. A long
   closing splits as any text does (ADR 0093).
4. **Questions still go to a person** (ADR 0077 decision 2, unchanged): no tool answers «¿tengo que ir en ayunas?»
   mid-conversation, because most studies have no text and the fasting rule is open. A tool is a separate decision.
5. **Edited in «Configuración → Preparaciones»**: every operator reads; an admin creates, edits (title, text,
   practices from the catalog) and deletes. `scripts.seed_study_preparations` loads a laboratory's first texts only
   (`data/study_preparations_dralorenzatti.json`, the eleven with a proposed mapping); afterwards the panel keeps them.

## Consequences

- Assumption 3 is answered for these studies as prose, not as computable hours: there is no strictest-fast
  computation (ADR 0022) and none is promised until the laboratory gives a rule.
- The mapping in the data file is ours (e.g. 24 h urine → the catalog's 24 h practices without calciuria; urocultivo →
  RDC only, since TIP and ATB belong to other cultures too). It goes to staging only and to the biochemist to validate
  before production.
- Texts written for the sede («Concurrir al laboratorio») also reach a home-visit closing.
- Golden scenarios are not touched: the prompt did not change and the closings are code's text.

## Amendment 2026-10-28 — questions are answered from the texts

Mariano, the same day: «Tenemos que trabajar en esto: "Cualquier pregunta sobre preparación en la conversación sigue
derivando a una persona."» Decision 4 is replaced: a tool, `lookup_preparation`, takes the studies the patient asks
about (or the order's, for «¿cómo me preparo?»). When every one has a text, code cites them as the closing does
(«Indicaciones del laboratorio:», each once); when one has none — most blood tests, until the biochemist confirms a
fasting rule (`q-re-ayuno`) — a person answers, never «no tengo esa información» (the same rule as a study without a
price). A study of several practices has a text when any of them does («Urocultivo»: RDC). The prompt no longer
says the bot has no preparation information. Golden `preparation_question_cites_the_text`;
`preparation_question_hands_off` (hemograma, no text) stays.

