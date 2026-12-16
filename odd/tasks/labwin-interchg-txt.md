# LabWin InterChg TXT export (API path removed)

Objective: confirmed orders leave as a LabWin 3.65 InterChg TXT the lab downloads from the panel and imports; everything about the LabWin REST API goes.
Branch: `feat/labwin-interchg-txt` (worktree `../labo-agent-labwin-txt`). Delivery: stacked PRs, squash merge (PR1 generator, PR2 export pipeline + panel, PR3 API removal). Runner: `uv run pytest` (Postgres); golden only with Mariano's OK.

## Specs

- **S1 ADR.** "ADR nuevo (siguiente número disponible): "Integración LabWin por TXT InterChg; API Cloud desestimada como camino principal". Marcá como superseded/deprecated los ADRs y docs que asumían la API como camino de producción." → ADR 0109. API-centred ADRs (0012, 0013, 0018, 0021, 0023, 0094, 0101, 0102) superseded; partly affected ones (0003, 0060, 0071, 0095, 0100) annotated.
- **S2 API removed (rewritten per L2).** "El camino API eliminarlo" / L2: "Eliminar todo lo relacionado a API." → delete `app/providers/labwin.py`, `mock_labwin/`, `railway.mock.json`, `docs/labwin-api.md`, `has_labwin_api`, `WRITES_PAUSED*`, `labwin_base_url`/`LABWIN_TOKEN_*`, the API write branch of `process_write`, their tests and docs. No sink interface with two implementations: there is one way out (the TXT). The live Railway `mock-labwin` service is not touched (follow-up for Mariano).
- **S3 Generator.** "Generador `labwin_txt`: función pura `orden(es) → bytes` (Latin-1, CRLF), sin I/O." Format per L1 «Formato»: header `; LabWin 3.65 - InterChg`, `;M` lines, `;D dd-mm-yyyy|HH:MM`, `;H dd-mm-yyyy|HH:MM`, `;T`, `;S`; `[Pacientes]` + 76 columns, `[Determinaciones]` + 20 columns, `[Data]`; per order `P <76>`, `D <20>` per practice, optional `C <texto>` with newlines as `{CrLf}`. "Campos ";" dentro de valores: sanitizar (reemplazar o quitar). Mantener la cantidad exacta de campos." Assumption: CR/LF stripped from every field too; characters Latin-1 cannot encode are transliterated or replaced, never a crash. Encoding configurable per tenant, default Latin-1 (L3).
- **S4 Practice gate.** "Si una práctica no tiene Abrev, NO se genera la orden: queda para un humano (gate explícito, nada de inventar códigos)." The whole order is held, never a dropped D line.
- **S5 Insurer gate.** "Mutual: código LabWin del lab, por tenant, con el mismo gate." Applied at export, not in the conversation. Assumption: a particular order needs the tenant's configured particular Mutual code, same gate.
- **S6 Numbering.** "estrategia configurable por tenant […] (a) `sucursal_virtual` (numeramos nosotros como "<suc>-<seq>" con una sucursal dedicada a labo-agent), (b) `rango_reservado` (secuencia desde un número base). Secuencia persistida en DB, atómica y sin duplicados. Siempre poner nuestro ID de orden en `IDOtroSistema`." AC: "La numeración nunca repite un protocolo, ni en concurrencia."
- **S7 Defaults.** "Campos que no tenemos: vacío o "0", según los defaults observados en el export real. Dejalos centralizados en una tabla de defaults". Taken from the sample's imported (suc 11) rows where they differ from the majority; every value an assumption until the lab confirms.
- **S8 Header per tenant.** "Encabezado `;M`, `;T` y `;S` por tenant."
- **S9 Delivery.** "guardar el TXT generado en el storage S3-compatible existente y exponerlo para descarga en admin (endpoint protegido y botón/listado si ya hay admin-ui). Registrar en DB qué órdenes salieron en qué archivo, para no exportar dos veces. Nada de enviarlo automáticamente a ningún lado." Design: confirmation queues the order (gate runs then, reason stored); an operator generates the file on demand from all pending orders of one sede; `;D`/`;H` are the batch's range.
- **S10 Held orders.** AC: "Prácticas o mutual sin mapeo → la orden no se exporta y queda marcada para revisión humana, con el motivo."
- **S11 Tests.** "Golden file con 2–3 órdenes FICTICIAS (paciente inventado, DNI falso): cantidad de campos, CRLF, Latin-1 (con ñ y tildes), `{CrLf}` en observaciones, numeración por sucursal, gate de Abrev/mutual faltante." + "Test opcional que, si existe el archivo local `local/labwin_sample.txt` (gitignored), parsea el export real y verifica que nuestro parser/formateador lo reproduce byte a byte en estructura (mismo header de columnas, mismo conteo de campos). Si no existe, se saltea." + a two-session concurrency test for S6.
- **S12 Privacy.** "Agregá `local/` al .gitignore si no está." AC: "Ningún dato real de pacientes en el repo ni en los fixtures."
- **S13 Limits.** "Production sigue en dry-run." "No cambiar el motor de conversación (tools engine) ni prompts de WhatsApp, salvo lo mínimo para disparar la exportación al confirmar la orden." "Nada directo a main; nada de secrets en código."
- **S14 Done.** "PR abierto contra main con ADR + código + tests en verde, descripción con un TXT de ejemplo ficticio y la lista de dudas abiertas: significado de `;T`/`;S`, mapeo de Sexo, estrategia final de numeración y formato del TXT de resultados." Plus: Latin-1 vs UTF-8, VALI on every order, `Origen`/`Operador` per tenant, particular Mutual code, surname/given-name split.

## Tasks

| ID | Specs | Route | Status | Commit |
|---|---|---|---|---|
| T1 | S3, S7, S8, S11 (golden + sample), S12 | inline | done (19 tests GREEN) | 7261919 |
| T2 | S4, S5, S6, S9, S10, S11 (concurrency) | inline | done (export tests GREEN, hook RED without it) | 366ad8a |
| T3 | S9 panel (endpoint + admin-ui list/button) | inline | done (permission tests, build, react-doctor 91) | 366ad8a |
| T4 | S2, S13 + its docs | delegated (long-session backstop) | done (369 passed, build, alembic head c4d9e1a7b2f5) | 4d52e09 |
| T5 | S1 ADR supersessions + docs | folded into T4 | done | 4d52e09 |

Route evidence: no parallel independent units with disjoint surfaces that each need a writer; T2–T4 share `engine.py`/`models.py`. All inline.

## Log

- **L1 (2026-12-16, Mariano, verbatim request):** see the pasted prompt «# Contexto … # No tocar» in the session of 2026-12-16; key fragments are quoted verbatim in S1–S14.
- **L2 (2026-12-16):** "Eliminar todo lo relacionado a API. Aca te paso el archivo correcto. /Users/mbagna/Desktop/sample.txt"
- **L3 (2026-12-16):** "Paso por un whatsapp. osea me lo mandaron por ahi. Y otra IA me lo genero devuelta." → the sample's bytes are untrustworthy (it is UTF-8: Ñ = C3 91); generate Latin-1 per spec, configurable, open question. Structure confirmed: 76 P / 20 D fields, CRLF, `11-29033` + Sucursal 11 with D Numero unprefixed, `{CrLf}` in C, Sexo 0–5 observed, VALI on 88/88 orders. The sample is lab Galizia's real data: only at `local/labwin_sample.txt`, gitignored.
- **L4 (2026-12-16):** asked which flow every lab takes without the API; Mariano: "A" → today's preingreso for all (no summary/confirm, preingreso closing, «Para cargar en LabWin»).
- **L5:** decisions while building: export re-reads today's coverage code (a code mapped later frees a held order); particular takes the «Particular» coverage row's code; `TrajoMuestra` 0 (sample comes after the load, as the old payload had); no hold on a missing DNI (preingreso never asks it, a held order could not be freed) — open question; abbreviations deduplicated like the closing; staging tenants get `sucursal_virtual` 90, production `tenants.json` none (no file until the lab decides).
- **L6:** T4 review: the writer turned the coverage panel's missing-code status into `not_needed`; restored `missing` (the export holds those orders) with copy «no salen en el archivo de LabWin hasta que lo cargues» and a panel test. `/reset` now deletes export items first (FK). Golden not run: labdemo scenarios expecting the summary/«quedó registrada» will fail (list in the PR).
- **L7:** native review: whole branch refused (`lens_context_budget_exceeded`); the export slice (7261919..366ad8a) reviewed with risk/resilience/reliability → approved and acknowledged; advisory R3-001/R4-001/R3-002 fixed in 934e52f (counter per sucursal, never below `first_number`; coverage read once; FNacim test). Stacked PRs opened: #250 (generator) → #251 (export + panel) → #252 (API removal). Golden not run; Railway mock-labwin cleanup manual.
