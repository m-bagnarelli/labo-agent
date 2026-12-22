# TFI ITBA: make the agent runnable, reviewable and measurable

Branch `feat/tfi-itba`. Delivery: work-unit commits; push, tag and publication are Mariano's call. Tests: `uv run --group test pytest -q`.

## Specs

- S1 «Demo local: chat sin WhatsApp y almacenamiento local para el TXT.» Local only; the engine, tools, outbox and panel are the real ones.
- S2 «Skill», loaded by the agent only when needed. Domain: home visits.
- S3 «aprobar, corregir o rechazar» each queued order before the file. Opt-in per laboratory (`labwin_txt.require_approval`), so existing ones see no change.
- S4 «Evaluación»: about 10 golden scenarios with task success, tools used, steps, latency and cost. Real-model runs need Mariano's OK.
- S5 README with the brief's 13 sections and an architecture diagram.

## Tasks

- [x] T1 local demo (S1), inline, e225583
- [x] T2 skill (S2), inline, 78cf24f
- [x] T3 order review (S3), inline, d2cbf6b
- [x] T4 evaluation report (S4), inline
- [x] T5 README and docs (S5), inline

## Log

- L1 2026-12-21: «Tengo un trabajo practico que entregar… Planeo entregar labo-agent como trabajo practico final, pero quiero ver si el proyecto cumple todo lo que me piden o necesitamos agregar o cambiar cosas» → plan → «Sí, arrancá» → local demo explained → «Ok».
- L2 2026-12-21: suite 382 passed, 1 skipped; the demo starts with Compose. Pending: real-model walkthrough and evaluation (credits), publication.
- L3 2026-12-21: from a clean clone at 54036a2: demo up, sample order photo read by the real model, order queued, not exported before approval, corrected, approved, TXT with the corrected DNI. Evaluation 10/10, USD 0.10. Suite 382 passed, 1 skipped. Home visit completed in the chat. Pending: publication (Mariano decides).
- Risk: item 1 (additive columns on persisted orders, reversible migration; off by default).
- L4 2026-12-21: Mariano chose to deliver this repository rather than a clean copy. Branch and tag `v1.0-tfi` pushed; main untouched.
