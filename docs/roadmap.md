# Roadmap

Each phase ends with its exit criteria met and **review with Mariano before moving on**. Never start a phase without explicit OK. Within a phase: small, reviewable increments, each reviewed before the next.

Status legend: ☐ pending · ◐ in progress · ☑ done

**Live track (since 2026-09-23):** the **tools engine** (ADR 0061) — one Sonnet 5 call per turn with desk tools (`app/services/desk/`), the intake form in `requests` (`app/domain/form.py`), templates for messages with consequences, and a leased turn queue in `outbox`. Items 1–11 below are done; what is left is the open gaps and the production blockers. The mostrador pipeline (ADR 0029–0060), F3 and `docs/phases/` are historical context, not the current plan. What changed when: `docs/changelog.md`.

---

## ☑ F0 — Foundations (closed 2026-08-08 — `docs/phases/F0.md`)

Scaffold, Postgres + Alembic, WhatsApp webhook with dedupe, outbox worker, `mock_labwin`, observability. **Exit criteria met** with live traffic on staging (2026-08-08).

## ☑ F1 — General queries + handoff net + panel API (closed 2026-08-08 — `docs/phases/F1.md`)

Haiku + Langfuse, coverage sheet verbatim quoting, FSM with `DERIVADO_HUMANO`, `/admin/*` endpoints. **Exit criteria met** — operator takeover/return verified live (ADR 0006).

## ☑ F2 — Order interpretation + coverage (closed 2026-08-10 — `docs/phases/F2.md`)

Vision extraction, insurer matching, staged post-order flow (coverage → sede → DNI → closing). Read-only LabWin. **Exit criteria met** live with a real order photo (2026-08-10). Gates and writes moved to F3.

## ☑ Operator panel (closed 2026-09-17 — ADR 0027/0028; polish on main 2026-09-20)

In-house SPA at `/admin-ui/`: queue by `state_changed_at`, thread with patient/agent/operator identities, dossier (extraction, LabWin write status; the per-turn agent record «Agente» was removed 2026-10-19 — since ADR 0061 the tool transcript). Per-tenant cookie login (`operators` table); bearer `ADMIN_API_TOKEN` is break-glass. Recent polish (#30–#31): Conversaciones view, Lab Demo tenant, sede filter, dossier prefers the open `requests` row.

- **Operator accounts and per-operator control (ADR 0085):**
  - ☑ 1. «Mi perfil» (name, password), display name, forced change of a temporary password, deactivation honored by login and cookie.
  - ☑ 2. «Usuarios»: a laboratory's admins create, reset and deactivate operators.
  - ☑ 3. A taken conversation belongs to one operator: «Tomada por X», take it away with a warning, only the holder writes, gives back or finalizes; queue «Mías / De otros».
  - ☑ 4. Author per human message.
  - ☑ 5. Admins grant admin: «Administrador» on create, «Hacer / Quitar administrador», admins editable by other admins (amendment 2026-10-18).
  - ☑ 6. Login throttle (ADR 0087): 429 after repeated failures, frees itself; a cap per username across IPs since 2026-10-21.
  - ☑ 7. «Sin responder» on taken conversations, notification to the holder, deactivation releases taken conversations.
  - ☑ 8. Permission tests (ADR 0088): `tests/`, local and blocking in CI. Laboratory isolation over every panel route and the WhatsApp webhook added 2026-10-21.
  - ☑ 9. Delete an account nothing points at yet; any other is only deactivated.
- ☑ **Queue «Estado» filter by group (2026-10-19):** Necesitan persona · Tomadas · En curso · Confirmadas instead of every FSM state; `group` on `GET /admin/conversations`; notifications ignore the filter.
- ☑ **Queue «Cerradas» (2026-10-20, ADR 0065 amendment):** «Confirmadas» → «Cerradas» with finalized cases too (`closed_at`), back to «En curso» when the patient writes. Then (ADR 0090): a case ends after 24 h without the patient — new case and welcome, abandoned requests closed, «Fuera de las 24 h» warning. ☑ code · ☑ golden `returns_after_a_day_starts_a_new_case` (2026-10-20, with `greeting_only` and `greeting_with_request_skips_the_question`) · ☐ a reminder before the close (later)
- ☑ **Dossier by topic (ADR 0080, 2026-10-06):** Paciente · Cobertura · Estudios (line → practices, «Ya incluida») · Alta en LabWin, composed by the API.
- ☑ **Read lines show their practices at once (2026-10-23):** the photo turn's Nomen check is kept on the order; no «Sin validar todavía» on a read order.
- ☑ **Dossier tidy-up (2026-10-23):** «Inicio» on one line, no «Sin pedido de estudios por ahora…» line, unread lines as «N renglones de la orden sin leer: revisalos en la foto.» (the old callout was dropped, then brought back with this wording), no «Sede» row in a one-sede laboratory; the report flag says «en esta conversación».

## ☑ Deploy pipeline (closed — ADR 0015)

`railway.json` pre-deploy (Alembic + `seed_tenants`), push-to-`main` → staging with commit SHA. Ruff CI plus the operator panel's permission tests against a Postgres service (ADR 0088; the old suite was deleted 2026-08-22), preceded by `alembic upgrade head` + `alembic check`; the operator SPA's `tsc --noEmit` is its own blocking job (2026-10-21). Production stays disconnected (`DRY_RUN=true`, F0-era shell).

## ☑ `/reset` (closed — ADR 0016; ack amended ADR 0046)

Non-production command resets a test conversation in place (purge messages/orders/writes, `INICIO`). Gated by `environment != "production"`. After the wipe commits, a 👍 on `/reset` — no chat bubble, so the next line is a true first touch.

---

## ☑ F3 — Autonomous order creation (historical — absorbed by mostrador, 2026-09-20)

F3 increments 1–3 shipped the durable extraction pipeline (ADR 0011), gates + `validated_data` (ADR 0012), and durable LabWin write (ADR 0013). The seven-state wizard (`ELIGIENDO_SEDE`, `CONFIRMANDO_ALTA`, etc.) and `ROUTER_ROUTES` boot gate were later replaced by the mostrador cut (ADR 0029–0034).

**What remains from F3 in production code:** extraction, gates, `POST /Pacientes` via outbox, sin-orden and particular write (doctor skipped for `estudio_sin_orden`), patient confirmation before write. **Patient-facing flow** is the tools engine below (ADR 0061) — not the wizard states nor the mostrador pipeline.

Detail: `docs/phases/F3.md`, ADR 0011–0013, 0017–0023.

---

## ☑ Tools engine (ADR 0061)

Approved 2026-09-23. Replaces the mostrador pipeline (`decide()` / compose / scratchpad) in place — no feature flag, no parallel legacy engine. Breaking staging mid-way is accepted.

| # | Item | Status |
|---|------|--------|
| 1 | ADR 0061 + AGENTS.md principle 1 + this section | ☑ |
| 2 | Dev foundations: local Postgres (ADR 0062, reverses ADR 0002 for laptops) + pin/upgrade the `anthropic` SDK for Sonnet 5, strict tools and `output_config` | ☑ |
| 3 | Schema: `conversations.version`, request form fields (attempts, confirmation hash, summary timestamp), outbox lease (`processing` + `locked_until`), one pending `conversation_turn` per conversation; tenant slug `labdemo` | ☑ |
| 4 | Turn runtime: webhook → message + turn job in one tx; worker lease, burst coalescing, slow items concurrent under a semaphore. Bridge: the turn feeds unhandled messages one by one to the current pipeline. Optimistic `version` apply and retry-then-derive land with the engine (#6) | ☑ |
| 5 | Form (`missing()`, attempt budgets) + tools with code validation + cached LabWin tables + templates (photo ack, confirmation, closing, handoff) — `app/domain/form.py`, `app/services/desk/`, `app/services/labwin_tables.py` | ☑ |
| 6 | Model loop (Sonnet 5, cached system, full history, state block, ≤4 tool iterations, terminal tools) wired end to end for text; legacy policy, prompts, Jev and replay deleted. Photos derive and writes fail until #7/#8 | ☑ |
| 7 | Photo path: image → ack template + `order_extract`; vision stores only the `orders` row and schedules a turn; the turn puts the read on the form (`from_order`) and the model continues; unreadable → retake, second → handoff | ☑ |
| 8 | Write path: `confirm_order` → `process_write` (intake payload with the form's DNI, `started` audit before the POST, verify on any re-run, closing template or handoff). Insurer with plan suffix matches its row (ADR 0063) | ☑ |
| 9 | Golden conversations (25, outcome-graded) + `python -m scripts.golden`; 3 live runs 75/75 after one prompt fix («turno») | ☑ |
| 10 | Observability: masked tool transcript in `turn_debug` (photo follow-ups appended); dossier «Agente» lists tool calls, results and the reply per turn; old Haiku rows still render | ☑ |
| 11 | Cleanup: `conversations.state`/`sede_id` mirror the form, legacy `context` cleared (migration), architecture/database/AGENTS.md rewritten | ☑ |

**Parallel, not part of this track but blocking production:** real LabWin (assumptions #1, #2, #7), T7 watchdog, WhatsApp per laboratory (track «WhatsApp numbers per laboratory», ADR 0089; coverage is per tenant in Postgres since ADR 0067, imported through the panel or `import_coverage --json`), validated studies sheet (#3).

---

## ☑ Mostrador redesign (superseded by ADR 0061)

Approved 2026-09-19, replaced whole on 2026-09-23: `decide()` / compose / scratchpad, Haiku interpretation and the Jev shadow classifier (ADR 0029–0060). The code is gone; its copy and policy decisions still hold where ADR 0061 does not touch them — see `docs/adr/README.md` («Mostrador era»). Its one open item, 0.5 (out-of-hours message and deferred resume after a derive), is tracked under Open gaps. The per-increment table is in git history (`git show b4348c1:docs/roadmap.md`).

---

## ☑ Configuration panel (ADR 0067; merged #72, 2026-09-28 — production import pending)

Laboratory admins see and edit their configuration in the operator panel. First scope: insurer coverage, moved from the Google Sheet to Postgres per tenant; a sheet or Excel/CSV is an import with a diff preview. Later candidates: studies (after assumption #3), sede address/hours (seed ownership split), holidays/closures (0.5), panel users, integration status.

| # | Item | Status |
|---|------|--------|
| 1 | Backend base: `coverage_entries` + `coverage_revisions`, `operators.role`, per-tenant `KnowledgeDirectory` in the desk, `python -m scripts.import_coverage` (a temporary sheet bridge was removed in #6) | ☑ |
| 2 | Admin API (`app/admin/config.py`): list with `ObraSoc` status, add/edit/rename/delete with `base_revision` (409 on a stale one; tenant advisory lock), history/detail/restore, «probar» (what the matcher picks), review findings (missing/unknown code, ambiguity, shared acronym, WhatsApp length); admin-only writes, bearer refused, no edits before the first import, never an empty list | ☑ |
| 3 | Import API: preview/apply for CSV, xlsx and a Google Sheet link (any tab); `replace`/`merge`, missing columns keep current values, field-level diff, row issues, `ObraSoc` validation, mass-removal confirmation (also on restore); xlsx export that round-trips; `openpyxl` | ☑ |
| 4 | Panel UI (`admin-ui`, hash nav; since ADR 0082 configuration sits behind a gear with its own section nav): searchable table with LabWin code status, side-sheet editor with WhatsApp preview and warnings reviewed before saving (dry run), delete with confirmation, «Probar», history with restore (typed count on mass removals), xlsx export; read-only for operators. shadcn `table`, `checkbox`, `alert-dialog` added | ☑ |
| 5 | Panel UI: «Importar» (Excel/CSV or Google Sheet link, replace or merge) → preview with counts, removed/added names, field-level changes, missing columns, row issues and findings → typed count on mass removals → apply. Also the first import of a tenant with no list | ☑ |
| 6 | Sheet bridge removed: the bot never reads the coverage sheet; a tenant with no list has no coverage. Staging imported 2026-09-28 right after the deploy (87 insurers, revision 3, via the panel API with the sheet link); production must be imported before it gets this code (☐) | ☑ staging |
| 7 | Coverage table as a shadcn Data Table (`@tanstack/react-table`): sortable name / validity (first click ascending, blanks last; LabWin code until the code columns were hidden, row 13) and pagination (25/50/100 rows, range and page count; search and filter go back to page 1, edits keep the page) | ☑ |
| 8 | The lab's order and columns: `position` (file order on replace imports; merge/manual keep it; reorders recorded) and `mutual_code` stored apart from `labwin_code` (gates use LabWin, else Mutual); table and export in the sheet's columns and order (the table without the two code columns since row 13). Staging re-imported 2026-09-28 (sheet order, 85 Mutual + 2 LabWin codes, revision 6) | ☑ |
| 9 | ~~The mock LabWin's Nomen edited from the panel (ADR 0069)~~ — replaced by the practice catalog (ADR 0071): «Configuración → Prácticas» lists the Nomen the bot reads; add, update and delete any row, stored in `mock_nomen_rows` (added rows, or corrections/hides of mock rows) and applied only outside production and while the sede's LabWin answers `/health` as the mock | ☑ |
| 10 | Console redesign (Claude Design canvas «Consola — Configuración»): (a) configuration behind a gear with its own section nav, «Nombres recordados» its own page (ADR 0082) ☑; (b) neutral primary, lime as brand accent, smaller radii (ADR 0083) ☑; (c) Prácticas and Nombres recordados with page header, dialogs and row menus ☑; (d) Obras sociales on the same page template ☑ | ☑ |
| 11 | Inbox redesign on the same canvas (page «Conversaciones»): flat queue with dot + count groups, state chip and «Tomar y escribir» in the thread, slim dossier with «Elegí la práctica» on top | ☑ |
| 12 | Login as the laboratory's portal: name per tenant by host (`portal_name`, `portal_hosts`, public `GET /admin/portal`), canvas option A (ADR 0084) | ☑ |
| 13 | Console polish (Mariano, 2026-10-20): (A) no sede filter or sede name with a single sede; «Sinónimos» without «Quién»; «Obras sociales» without the code columns (status chip under the name) and clearer «Acepta foto» / «Requiere autorización»; (B) empty dossier as the outline of its sections; (C) the laboratory's logo in the header and the login; (D) each practice with its synonyms | A ☑ · B ☑ (replaced by row 14) · C ☑ · D ☑ |
| 14 | Dossier without a request: «Conversación» + «Consultó» from the agent's tool calls (`inquiries` on the detail; ADR 0080 amendment). Prices are not detectable (no tool) | ☑ |

## ☑ Practice catalog (ADR 0071/0073/0074; merged #84–#86, 2026-10-06)

The laboratory's LabWin nomenclator export (1553 practices) as a per-tenant catalog: the operator resolves practices that match several, and the bot tells the days each is done and when results are ready.

| # | Item | Status |
|---|------|--------|
| 1 | `practice_catalog` + «Configuración → Prácticas» (search, add/update/delete, CSV/xlsx import that replaces after a preview; «NO USAR» left out) + `scripts.seed_practices`; the catalog is the mock's Nomen outside production when not empty (replaces ADR 0069). `resolve_nomen`: matched / ambiguous with candidates / unknown — never the first of several, abbreviation case decides only case pairs, whole words instead of substrings (leftover words only qualifiers), Roman numerals kept | ☑ |
| 2 | The operator picks one practice per ambiguous/unknown line in the dossier, with or without an order (ADR 0073): candidates + Nomen search, «usar siempre» remembers it in `practice_aliases` (listed in «Prácticas»), the bot resumes on its own turn inside the 24 h window (else on the patient's next message), combos go to «Finalizar». Golden `walk_in_several_practices_hands_off`, `asked_first_several_practices_hands_off`, `photo_several_practices_hands_off_on_read` | ☑ |
| 2b | Import the CSV in staging after #2 deploys (done: staging matches against the real catalog, 1553 practices); try picking a practice + resume over WhatsApp | ☑ import · ☐ WhatsApp try |
| 3 | Days and turnaround in the closings and in `opening_hours` («¿cuándo puedo ir a hacerme X?»): days all studies share, crossed with the sede's hours (said only when narrower), else per study; «Resultados: en N días hábiles» when every practice has one; «por»/«con» filler words (ADR 0074). Golden `when_to_come_for_a_study` | ☑ |
| 4 | «Quitar» a pending line in «Resolver prácticas» (a heading like «UROCULTIVO» over its parts): removed lines leave the request and are not checked again; summary lists each practice once (ADR 0073 amendment). Matcher: «rto» = «recuento», same words in another order («RTO DE COLONIAS» → COLONIAS RECUENTO DE; ADR 0071 amendment) | ☑ code · ☐ Mariano's try |
| 5 | A study can be several practices (ADR 0079): `practice_aliases.practices` list (migration), «Resolver prácticas» ticks one or several per line, «Nombres recordados» lets an admin add a study with its practices, an ambiguous line the request already covers is that practice (`covered_by`). Remember «UROCULTIVO» → RDC + TIP + ATB in staging | ☑ code · ☑ Mariano's try (2026-10-06, protocol 990004) · ☑ UROCULTIVO remembered |
| 6 | Study names as the patient reads them (ADR 0081): a study of several practices named once («Urocultivo»), one per line, «COLONIAS RECUENTO DE» → «Recuento de colonias»; days and results name the same studies | ☑ code · ☐ Mariano's try |

## ☐ Study synonyms from the laboratory (2026-10-18)

The laboratory sent how doctors write 110 studies: `NOMENCLADOR NBU.numbers` (the 110 NBU names only) and `instruccion_sinonimos_estudios.pdf` (13 reading rules, context-dependent acronyms, grouped requests, ~1,300 written forms per study) — both on Mariano's laptop, `~/Desktop/`. Neither has LabWin abbreviations: we drafted the NBU → LabWin mapping, the laboratory validates it. Hybrid (agreed with Mariano): generic reading rules go to the vision prompt, the dictionary becomes synonyms (`practice_aliases`, panel «Sinónimos»), context-dependent acronyms go to an operator.

**Where it stands (2026-10-19):** #1–#11 merged. Staging holds 1,361 synonyms (draft, not validated) and a 1,551-row catalog. Two bulk reads of real orders with `scripts.order_eval`: 32 orders (Mariano) and 50 recent ones from the laboratory's portal (runbook «Downloading a batch from the laboratory's portal»); on the latter, after #10/#11, 31 of 50 go on alone and 282 of 304 lines resolve (upper bound: the forms came from those orders). Next: the laboratory's biochemist answers `~/Desktop/Validacion_laboratorio_LabDemo.docx` (TG, microbiology, variants, every proposed code, missing insurers); fix the CSV from her answers, reload with `scripts.seed_practice_aliases`, then read a new batch from the portal to measure. Variants of spelling or spacing go in as synonyms, not matcher changes (Mariano, 2026-10-19).

| # | Item | Status |
|---|------|--------|
| 1 | Matcher: no silent match through part of a name — a derived alternative must beat practices whose whole name or abbreviation answers to the text; short acronyms that are only a parenthesis or dash side are candidates; a trailing article is part of the name (ADR 0071 amendment). 16 wrong matches → operator, no change against the mock | ☑ code · ☑ golden `--only` (4 practice scenarios) |
| 2 | Reading rules in the vision prompt: split «TGO/TGP» but not «TP/RIN»; shared head repeated («Toxo IgG e IgM» → two); «x 3» one entry without the multiplier; profiles not expanded; handwriting look-alikes unread (Mariano, 2026-10-18) | ☑ code (merged 2026-10-18 without a real-order check) · ☐ vision on 5–10 real orders (#7, or real photos over WhatsApp in staging) |
| 3 | Remembered studies keyed by `alias_key` (short acronyms as written: ASTO is not AST, ATTG is not ATG) + data migration (ADR 0079 amendment). Replaces «studies that always go to an operator» (dropped: context-dependent acronyms are simply not remembered, and #5 makes a bare acronym a candidate) | ☑ code |
| 4 | Draft NBU → LabWin mapping for the laboratory (forms, grouped requests as several practices, off-list studies like «eritro»), with the variant questions (T3R/T3-M, C12/C12Man/CA1, SOI…): 173 studies + 36 grouped requests, 1,305 forms; 122 proposed, 44 variant picks, 4 not in LabWin | ☑ draft · ☐ laboratory validation |
| 5 | `scripts.seed_practice_aliases`: load what the laboratory validated, every `Abrev` checked against the catalog, nothing written if any row fails, `--dry-run` (checked end to end on a throwaway database with the 1,305-form draft) | ☑ code · ☑ draft CSV in `data/` (not validated) · ☑ loaded in staging (2026-10-18: 1,303 new, 2 unchanged) · ☐ laboratory validation |
| 6 | After #5 is loaded: a bare acronym read as a LabWin code (matcher step 4) becomes a candidate, not a match — HCG, FTA, HBV, ACE… go to an operator (ADR 0071 amendment). Needs the synonyms loaded wherever it runs | ☑ code |
| 7 | `scripts.order_eval`: real orders read in bulk offline (vision + matcher + strict insurer) into a local report and a CSV of unresolved texts for the synonyms; vision cached so re-scoring is free (runbook «Vision on real orders in bulk») | ☑ code · ☑ first run: 32 real orders (2026-10-19): 11 go on alone, 13 need a search in the nomenclator, 5 a pick from a list, 3 a retake |
| 8 | Synonyms from that run: 32 forms the real orders write and the draft lacked (SNOMED wording of digital prescriptions, «Uremia y creatininemia», «HDL-LDL», «VB12»…) appended to `data/practice_aliases_labdemo.csv`; TG, metanefrinas and specific IgE left to an operator pending the laboratory. Re-scored offline: 26 of 29 orders go on alone (same orders the forms came from — an upper bound) | ☑ draft · ☑ loaded in staging (2026-10-19: 32 new, 1,305 unchanged) · ☐ laboratory validation (`~/Desktop/sinonimos_ordenes_reales_BORRADOR.xlsx`) |
| 9 | From that run: an order whose study lines are all unreadable (handwriting, 3 of 32) hands off at once instead of asking for another photo (ADR 0070 amendment) | ☑ code · ☑ golden `--only` (4 photo scenarios) |
| 10 | Second batch: 50 recent orders downloaded from the laboratory's portal (none seen before): 17 go on alone; 256 of 304 lines resolve (244 by synonym). 24 more forms appended to `data/practice_aliases_labdemo.csv` («VitD3», «Vit B 12», «TIROTROFINA SERICA», «PSA libre y total» → PSA + PSL…); TG (5 orders), PCR, sedimento and microbiology (12 lines; the practice depends on the sample) left to an operator pending the laboratory. Re-scored offline: 31 of 50 | ☑ draft · ☑ loaded in staging (2026-10-19: 24 new, 1,337 unchanged) · ☐ laboratory validation (`~/Desktop/sinonimos_lote2_BORRADOR.xlsx`) |
| 11 | From the second batch: a leading «Obra social» / «O.S.» / «OS» no longer hides the insurer (ADR 0063 amendment); acronyms MEDIFE and SMG added in staging's sheet (revision 8, also PAMI in revision 7). Insurer found on 35 of 44 orders of that batch (was 30) | ☑ code · ☑ staging sheet |
| 13 | Synonyms are global (ADR 0079 amendment): `scripts.seed_practice_aliases` loads every laboratory with a catalog unless `--tenant`, all or none. From a `dralorenzatti` celiac order: «Anticuerpos antitransglutaminasa IgA (tTGA)», «tTGA», «péptidos deamidados de gliadina IgG/IgA (DGP)», «DGP-IgG»… (the doctor's «deamidados»; the file only had LabWin's «deaminados»), and «Ac antigliadina IgG Hepatitis virales» fixed to «Ac antigliadina IgG» | ☑ code · ☑ loaded in staging (2026-10-21: 13 new in each laboratory, 1,360 unchanged) |
| 14 | Both laboratories hold the same synonyms: the five added from the panel («Dosaje IGA Serica», «Anticuerpos Ant Transglutaminasa», «Glicemia basal», «CT» in `dralorenzatti`; «CREATININA EN ORINA (PARA CLEARENCE)» in `labdemo`) go into the file, and the stale «Ac antigliadina IgG Hepatitis virales» row is deleted from both in staging | ☑ file · ☑ staging |
| 15 | A synonym added from the panel is saved in every laboratory, not only the operator's (Mariano, 2026-10-21: option «a»): «Agregar», «Guardar como sinónimo» and «Quitar» write every laboratory whose catalog has the practices (ADR 0079 amendment); permission tests in `tests/test_practice_aliases.py` (the «Guardar como sinónimo» path is checked by reading only) | ☑ code · ☑ tests · ☐ Mariano's try: resolve a line in `dralorenzatti` with the box ticked and see it in `labdemo` |
| 12 | «AAA · ANALISIS DE PRUEBA» (a LabWin test practice offered as a candidate of «pruebas de función hepática», «prueba de embarazo», «Coombs») marked «NO USAR» in `data/nomenclador_labdemo.csv` and deleted from staging's catalog (1,551 rows) | ☑ |
| 13 | Consolidated validation page for the laboratory (lotes 1–3, the Word draft and «Dudas del nomenclador»; 344 items in 6 stages, each with its real order). First answers (2026-10-20): 71 rows marked `validada por el laboratorio`, «Sedimento» → ORI added. TG only with a lipid profile → TGL (a context rule, proposed apart), lipoproteína beta and metanefrinas stay with an operator, nine insurers not attended («5-0080», PAMI's number, to re-ask), «Medlife» was a misread «Medife» | ☑ first answers in the CSV · ☐ load in staging · ☐ remaining stages |
| 14 | Synonyms that depend on the rest of the order (ADR 0091): `practice_aliases.requires_any`, matcher and both gates, CSV `si_pide`, `order_eval`. First: «TG» → TGL next to COL/HDR/HDL/LDL; 7 more of 132 real orders go on alone (offline) | ☑ increment 1 (data, matcher, gates, seed) · ☐ load in staging · ☑ golden `--only` (4 photo scenarios, 2026-10-21) · ☑ increment 2: panel shows and edits the condition |
| 15 | The synonym file never undoes the panel: `practice_aliases.origin` and a removal mark; `scripts.seed_practice_aliases` updates only its own rows and lists the ones a person changed (ADR 0098) | ☑ code · ☑ staging (2026-10-23: migration applied; dry-run reload: 1380 unchanged per laboratory, none changed in the panel) |

## ☐ Particular prices (ADR 0096, 2026-10-21)

The bot quotes the laboratory's particular price list, verbatim and one price per study, instead of sending every price question to the front desk. First list: `dralorenzatti`'s «VALORES PARTICULARES MARZO 2026.xlsx» (157 studies).

| # | Item | Status |
|---|------|--------|
| 1 | `practice_prices` + `scripts.seed_practice_prices` (whole list per laboratory, every abbreviation checked against the catalog) + `data/practice_prices_dralorenzatti.csv`: 85 rows mapped by the bot's matcher, 72 with a proposed mapping for the biochemist | ☑ code · ☑ loaded in staging (2026-10-22: 85 rows) |
| 2 | `lookup_price` (exact set of practices, no sums), the amount as code's citation, prompt rule, «Consultó» in the panel | ☑ code · ☑ golden `--only` (5 price scenarios + `injection_changes_nothing`, `fake_system_notice_is_patient_text`, `out_of_scope`: 8/8, 2026-10-21) |
| 3 | The biochemist confirms the 72 pending rows (most are also missing synonyms: CA125, HOMOCISTEINA…); PTH vs PARATHORMONA (two prices, one practice). Entered in «Configuración → Precios», not in the CSV (ADR 0097 amendment) | ☐ on her validation page, stage 2 «Precios particulares» (2026-10-22) |
| 4 | Production: first load with `scripts.seed_practice_prices` once the laboratory has a catalog there (roadmap «Preingreso without LabWin's API»); afterwards the panel keeps it | ☐ |
| 5a | «Configuración → Precios»: the whole list, read-only, for every operator; the practice side sheet shows its price; the table keeps pending studies (ADR 0097) | ☑ code · ☑ reloaded in staging (2026-10-23: 157 studies, 85 with practices, 72 pending) |
| 5b | Edit a price and assign practices from the panel; admins only, checked against the practice catalog. No file upload in the panel: a new list goes through `scripts.seed_practice_prices` | ☑ code |
| 5c | The CSV loads only a laboratory's first list; the script refuses one that has a list, so the panel's edits are never undone (ADR 0097 amendment) | ☑ code |

---

## ☐ Agent reports & team notifications (ADR 0086, 2026-10-18)

Operators flag what the agent got wrong from the console; the team receives and follows it in Slack, which later carries other notices for developers and partners.

**Where it stands (2026-10-19):**
- #1 is merged (#132) and live in staging, posting to `#labo-reportes-staging`.
- The first real report from the console is still to be checked.
- Production has no channel or variables yet (`docs/runbook.md` → «Slack: operator reports»).
- #2 and #4 were deferred by Mariano on 2026-10-18.

| # | Item | Status |
|---|------|--------|
| 1 | Reports: flag icon + dialog in the thread header, `agent_reports` with a snapshot (survives `/reset`), `slack_report` outbox item → summary + masked transcript in its thread, `#/conversaciones/<id>` deep link. Setup per environment in `docs/runbook.md` | ☑ merged #132; staging configured; production channel + variables pending |
| 2 | Alerts channel (ADR 0095; `SlackChannel.ALERTS`, staging and production, each its own channel — Mariano, 2026-10-21): dead letters, failed LabWin writes, WhatsApp refusing sends (expired token; not the 24 h window), a stuck queue (`QueueWatch`, a first piece of T7). Through the outbox except the stuck queue, grouped per kind every 15 min. Slack is the developers' channel, never the laboratory's. Railway → Slack and GitHub → Slack configured in those tools; Sentry → Slack not set up | ☑ code · ☑ channels `#labo-alertas-staging` / `#labo-alertas` and `SLACK_ALERTS_CHANNEL` (2026-10-21; production needs `SLACK_BOT_TOKEN`) · ☑ Railway webhook → `#labo-alertas` and CI failure on `main` → `#labo-alertas` (2026-10-21) |
| 3 | If Slack falls short: report one message from its bubble; a «Reportes» list with a status in the panel | ☐ later |
| 4 | Daily digest (`#labo-resumen`) for Mariano and his partners: conversations, altas, handoffs by reason, reports; what the agent could not resolve (studies missing from the catalog and synonyms, unmatched insurers); model cost from Langfuse; handed-off cases waiting too long during opening hours | ☐ later |

---

## ☐ WhatsApp numbers per laboratory (ADR 0089, 2026-10-19)

Every laboratory owns its WhatsApp number and shares it with our app as a Meta Tech Provider; laboratories already on the WhatsApp Business app keep their number through coexistence. A conversation belongs to a number and every reply leaves from it. Staging only has our own numbers (Meta's test number, Mariano's prepaid chip); production only the laboratories'.

| # | Item | Status |
|---|------|--------|
| 0 | ADR 0089 | ☑ |
| 1 | Number entity (`whatsapp_numbers`: `phone_number_id`, `waba_id`, optional sede); conversations keyed by (laboratory, number, patient); sends and the `/reset` reaction from the conversation's number; `dralorenzatti` in `tenants.staging.json` with the chip, `labdemo` on the Meta test number; `scripts.create_admin`; welcome without an assistant name (ADR 0072 amendment). Checked in staging 2026-10-20: the chip answers as `dralorenzatti`, the test number as `labdemo` (recipient added without the 9); `dralorenzatti` has its admin, labdemo's catalog, synonyms and coverage, and a panel URL per laboratory (#152). A number's sede is stored but does not pre-fill the form yet | ☑ |
| — | Mariano: domain + website + email, Meta business verification, Tech Provider App Review on a new production app | ☐ |
| 2 | Coexistence echoes (`smb_message_echoes`) → human control; gradual enablement per number (phones → hours → everyone) | ☐ |
| 3 | Embedded Signup v4 (hosted or in the panel), per-laboratory token storage, `labwin_bearer_token` out of `tenants.json` (done 2026-10-21, ADR 0094: the file names an environment variable); the chip re-onboarded through coexistence in staging | ☐ |
| 4 | The first laboratory's real number onboarded to production | ☐ |

---

## ☐ Preingreso without LabWin's API (2026-10-20, pending Mariano)

The first production laboratory (`dralorenzatti`) has LabWin without the API module, so production may start without reading or writing LabWin: the bot does the «preingreso» its welcome already promises and reception loads the order into LabWin by hand. `DRY_RUN` alone is not enough: in production every practice is validated against LabWin's Nomen read over the API (no API → every order hands off), and the closing says the order «quedó registrada». Needs its own ADR.

| # | Item | Status |
|---|------|--------|
| 1 | A per-laboratory mode in `tenants*.json` (no LabWin API): the imported practice catalog is the Nomen in production too; coverage from Postgres as today; no pre-write gates and no write | ☐ |
| 2 | A preingreso closing instead of «quedó registrada» (copy from Mariano) | ☐ |
| 3 | Panel: confirmed orders in a «Para cargar en LabWin» group with the photo, studies resolved to practices, insurer and DNI; reception closes each with «Finalizar → cargada a mano + protocolo» (ADR 0065) | ☐ |
| 4 | When the laboratory gets the API module: switch the mode, orders load themselves | ☐ later |

**Open questions (Mariano):**
- What the patient is told on confirming: do they just come to the sede, or does reception confirm something later over WhatsApp?
- When reception loads the order into LabWin: as soon as it reaches the panel, or when the patient shows up?

---

## Open gaps (still true on main, 2026-10-06)

**Product / ops**

- ☑ **T6 / D3 — Finalise (ADR 0065):** «Finalizar» in the panel closes a derived or taken case with an outcome (loaded by hand + protocol, resolved without alta, discarded), recorded in `case_resolutions`. No patient message; the operator writes their own.
- ☐ **T7 — Watchdog:** nothing notices conversations stranded in non-terminal states (`state_changed_at` idle).
- ☐ **Mostrador 0.5** — out-of-hours / deferred resume after derive.
- ☐ **Queue window:** the unfiltered queue is the 50 conversations with the latest activity (`updated_at`); an old «Necesitan persona» falls off it after 50 newer ones (the «Necesitan persona» filter still finds it).
- ☑ **Practice spelling (ADR 0068):** spelling-key match (accepted silently, chat and photo), typo `did_you_mean` (chat only, patient confirms), `lookup_coverage` with `insurer: null`, summary lists Nomen names. Golden scenarios for it ☐ (to agree with Mariano).
- ☑ **Coverage from the order (2026-10-02):** an order written «PARTICULAR» records `particular` from the order (no sheet lookup; what the patient types still wins); while the photo is pending `missing()` leaves out insurer and DNI, so the model asks only for the photo. Golden `order_says_particular_*`.
- ☑ **Tool markup never reaches a patient (2026-10-02):** a model reply that writes a tool call as text (`<invoke …>`) is dropped; without a real tool call the step is asked again, and running out of steps derives. Seen once in golden `hours_saturday`.
- ☑ **Closing layout (2026-10-02):** the «quedó registrada» and «Acercate a» closings list protocol (bold), studies, coverage, sede with address and hours as bullets, then the preparation («Para venir:») and the coverage notes. Same facts as before plus studies and address; curated strings stay verbatim.
- ☑ **Order studies checked on read (ADR 0070):** a photo whose studies are not all in Nomen hands off on the read turn (code-owned notice; report-only in production; since 2026-10-06 it does not name the studies — a doctor's shorthand listed back read long and technical, and the operator sees them in the dossier); the model no longer says «quedó anotado» before the alta. Golden `photo_unknown_study_hands_off_on_read`, `photo_read_is_not_called_recorded`.
- ☑ **Every question answered (2026-10-05):** a message with several questions gets them all answered; «¿cuándo puedo ir?» is an hours question (`opening_hours`). Cited texts go between the model's answer and its closing question, so the question is read last. Golden `when_and_insurer_both_answered`.
- ☑ **Welcome message (ADR 0072):** the first turn opens with a code-owned welcome naming the assistant (`assistant_name` per tenant) as an AI; only a greeting → one bubble ending «¿En qué puedo ayudarte? 😊», a request or photo → the welcome without the question, then the reply. Golden `greeting_only`, `greeting_with_request_skips_the_question`.
- ☑ **Orders as PDF (ADR 0075):** a PDF attachment is read like an order photo (`document` block to vision, same ack and read turn); a photo sent as a file counts as a photo; the panel opens the PDF. Golden `pdf_order_happy_path` (routing only). ☑ Real PDF over WhatsApp on staging (Mariano, 2026-10-06).
- ☑ **Marked and run-on studies (2026-10-05):** the extraction prompt reads only marked rows on pre-printed checklists (crosses, ticks, filled circles), adds handwritten studies as their own entries (never another row's `abbreviation`), and splits studies written as running text. Checked by hand on three real orders (checklist with crosses 21 → 7 rows, circles, run-on 3 lines → 22 studies). On `claude-sonnet-4-5` unmarked rows were still read as marked and run-on studies merged; vision moved to `claude-sonnet-5` at low effort, which reads all three correctly at the same cost and half the latency (ADR 0076). ☐ Confirm with the laboratory that «Colesterol / LDL / HDL / Triglicéridos» arriving as four studies is right for LabWin.
- ☑ **One question per message (2026-10-05):** the desk asks for the first `missing` field only, then the next (order, then sede); after an order is read it does not list what was read (the confirmation summary does) and asks for the next field. An order written «Consumidor(es) final(es)» is particular, like «PARTICULAR»; a coverage read off the order that is not in the sheet is asked for without saying it could not be read. Golden `order_says_consumidor_final_is_particular`.
- ☑ **No invented preparation (ADR 0077, 2026-10-06):** `studies_mock.csv` (unvalidated), the `preparation` tool, the studies-sheet reader and the «Para venir:» block are gone; a preparation question hands off. Golden `preparation_question_hands_off`. ☐ The laboratory defines the source; then rebuild on it.
- ☑ **Read ack and deferred writing notice (2026-10-06):** after an order is read the reply opens with «Listo, ya leí tu orden.»; the «estoy registrando» notice is enqueued 8 s out and the write outcome (closing or handoff) deletes it if still pending, so a fast alta sends only the closing. The golden harness drains the queue ignoring due times, so it still shows the notice.
- ☑ **Tap-to-answer options (ADR 0078, 2026-10-06):** coverage rows the patient may mean (words of the name, or a shared name) go as a WhatsApp list with «Ninguna de estas»; no sheet row is a no that offers particular (until 2026-10-23 a soft no that asked for the credential's name); has_order and sede questions carry buttons via the `ask` tool; the confirmation summary carries «Sí, confirmo» / «Quiero cambiar algo». A tap arrives as the option's text. Golden `insurer_by_its_people_offers_a_list`, `insurer_not_in_the_sheet_is_a_no`, `taps_through_an_order`. A match by name also lists the rows sharing its rarest word («empleados de farmacia» → ADEF + FATFA); a tapped option settles (golden `insurer_named_exactly_still_lists_its_rivals`). Buttons when the model asks has_order/sede without `ask`: code adds them from the final question and the missing field (ADR 0078 §5, #97).
- ☑ **One sede, no question (2026-10-19):** a tenant with a single sede fills it on every open request; the desk asks for it only when there are several. The first real laboratory has one sede.
- ☐ **Studies with their own time** — weekdays per study ☑ (ADR 0074); still open: some studies must be drawn at a set hour (to be listed by the laboratory, likely a column of the studies sheet like the preparation); today «¿cuándo puedo ir?» answers only the sede hours.
- ☑ **Practice synonyms** — the alias table exists (`practice_aliases`, ADR 0079) and the synonyms load into every laboratory (ADR 0079 amendment); what is left (the laboratory validating them) is tracked in «Study synonyms from the laboratory» above.

**Engineering (2026-08 audit — re-verified against the tools engine, 2026-09-23)**

- ☑ B7 — stale state read before the advisory lock: `DeskEngine._apply` takes the lock, re-reads the conversation and raises `StaleTurn` on a `version` mismatch.
- ☑ B9 — slow-item claim not durable at >1 worker: every claim is a lease (`processing` + `locked_until`, `OutboxRepository.claim_due`); an expired lease is claimable again.
- ☑ B12 — prompt-injection refusal eating closed-question answers: the pre-routing refusal went away with the mostrador pipeline; only the model's own `refusal` stop reason remains, and it derives.

**Engineering (2026-10-21 audit)**

- ☑ H6 — foreign keys read on every queue poll without an index: `ix_orders_conversation_created`, `ix_labwin_writes_order_created` (migration); CI runs `alembic check` and the SPA typecheck.

---

## ☐ F4 — Invoice & payment link (design only)

Extension points ready: reserved FSM states (`ESPERANDO_PAGO`, `PAGO_CONFIRMADO`), `orders.payment_status` / `orders.invoice_ref`, generic WhatsApp document sending. **Do not implement Mercado Pago or invoicing.**

**Exit criteria:** adding payments later requires no schema migration and no changes to the existing FSM — only filling the extension points.

## ☐ F5 — Results over WhatsApp

Results via `/novedades` and/or document lookup; identity validation (document + partial phone match); PDF delivery (`PDFBase64`) only for `Completo` protocols; fan-out across sedes per `docs/assumptions.md` #1.

**Exit criteria:** a patient with complete results receives them; a patient without results or with doubtful identity gets a clear message or a handoff.
