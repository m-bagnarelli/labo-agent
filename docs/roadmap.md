# Roadmap

Coarse strategic map: what is live, what is open, and what blocks production. It is **not** a per-increment log — that lives in `docs/changelog.md`; design rationale in `docs/adr/README.md`; closed-phase detail in `docs/phases/`. In-flight work is tracked per feature under `odd/tasks/<feature>.md` + its Engram mirror.

Status legend: ☐ pending · ◐ in progress · ☑ done

**Live engine:** the tools engine (ADR 0061, since 2026-09-23) — one Sonnet 5 call per turn with desk tools (`app/services/desk/`), the intake form in `requests` (`app/domain/form.py`), templates for messages with consequences, and a leased turn queue in `outbox`. For how it works today read `docs/architecture.md` «How it works today».

---

## Done (live on main / staging)

One line each; the detail is in `docs/changelog.md` and the ADRs.

- **F0 — Foundations** (2026-08-08, `docs/phases/F0.md`): scaffold, Postgres + Alembic, WhatsApp webhook with dedupe, outbox worker, `mock_labwin`, observability.
- **F1 — General queries + handoff net + panel API** (2026-08-08, `docs/phases/F1.md`): coverage sheet verbatim quoting, FSM with `DERIVADO_HUMANO`, `/admin/*`.
- **F2 — Order interpretation + coverage** (2026-08-10, `docs/phases/F2.md`): vision extraction, insurer matching, read-only LabWin.
- **F3 — Autonomous order creation** (`docs/phases/F3.md`): extraction, pre-write gates, durable `POST /Pacientes`, patient confirmation before write. The patient-facing flow is now the tools engine, not the old wizard states.
- **Tools engine** (ADR 0061, 2026-09-23): replaced the mostrador pipeline (`decide()` / compose / Haiku / Jev) whole.
- **Operator panel** (ADR 0027/0028): in-house SPA at `/admin-ui/`, per-tenant cookie login (`ADMIN_API_TOKEN` is break-glass), accounts and per-operator control (ADR 0085), queue groups and «Cerradas» (ADR 0090), dossier by topic (ADR 0080), login throttle (ADR 0087), permission tests (ADR 0088).
- **Deploy pipeline** (ADR 0015): push-to-`main` → staging, Alembic + `seed_tenants` pre-deploy, Ruff + permission tests + SPA `tsc --noEmit` blocking in CI.
- **`/reset`** (ADR 0016/0046): non-production conversation reset in place, 👍 ack with no bubble.
- **Configuration panel** (ADR 0067, #72): insurer coverage moved to Postgres per tenant, import (CSV/xlsx/Sheet) with diff preview, panel editing and history. **Production import still pending** — see Production blockers.
- **Practice catalog** (ADR 0071/0073/0074): per-tenant LabWin nomenclator (1553), operator practice resolution for ambiguous/unknown lines, days each study is done and results turnaround in closings.
- **Particular prices** (ADR 0096/0097): the bot quotes the laboratory's own list as one total; panel editing. Partial — see Open tracks.
- **Study preparation** (ADR 0108, 2026-10-28): the laboratory's texts per practice, quoted at the closing; «Configuración → Preparaciones». Partial — see Open tracks.

---

## Open tracks

### ☐ Study synonyms from the laboratory
Doctors' written forms become synonyms (`practice_aliases`, panel «Sinónimos»); generic reading rules live in the vision prompt; context-dependent acronyms go to an operator. Staging holds ~1,382 synonyms (draft, not validated) against the 1,551-row catalog. Bulk reads with `scripts.order_eval` (runbook); last batch of 50 portal orders: 31 go on alone.
- ☐ **Blocker — laboratory validation:** the biochemist answers `~/Desktop/Validacion_laboratorio_LabDemo.docx` (synonyms, variants, TG, microbiology, missing insurers, every proposed code). Then fix the CSV, reload with `scripts.seed_practice_aliases`, read a new portal batch to measure.
- ☑ Biochemist answers of 2026-10-24: «CT» → COL validated, «CREATININA EN ORINA (PARA CLEARENCE)» → CDC (CSV; the panel row still to align, ADR 0098).
- ☑ What is not a clinical analysis (ecografía, ECG, Holter, placas, mielograma…) answers «En el laboratorio no hacemos …» (2026-10-26, ADR 0103).
- ☑ PPD and any LabWin practice the laboratory does not do: «El laboratorio no la hace» on the catalog row (2026-10-26, ADR 0103).
- ☑ Staging: PPD ticked in `dralorenzatti` and `labdemo` (2026-10-26). An edit that does not send the mark keeps it.
- ☑ Biochemist, 2026-10-28: «parasitológico» is almost always the seriado one, usually asked with the Graham test; «en fresco» only when the order says so. «parasitológico», «parasitológico seriado (de materia fecal)», «coproparasitológico (seriado)» → PAR; «parasitológico en fresco» → PMF; «test de Graham», «Graham» → EAN, validated (CSV; staging reloaded with `scripts.seed_practice_aliases`).
- ☑ PAR's particular price (2026-10-28): the list's «PASARITOLOGICO» ($20.000) was waiting on «¿Seriado (PAR) o en fresco (PMF)?»; the biochemist said seriado. Renamed «PARASITOLOGICO» and mapped to PAR in the CSV and in staging (row edited the panel's way; the panel cannot rename a row).
- ☐ EAN's particular price (test de Graham): not on the list; the biochemist is checking it.
- ☑ The bare «Graham» synonym is gone (2026-10-28): its key is «gram», the same as «Gram» (the stain, BDG «BACTERIOLOGIA DIRECTA-GRAM»), so «Gram» read as the Graham test. «test de Graham», «escobillado anal», «test de la cinta adhesiva» and «búsqueda de oxiuros» stay. Removed in staging the panel's way (`delete_everywhere`), so a reload of the file does not bring it back.
- ☐ Ask the biochemist about HIV's turnaround (catalog 3 working days, she says next day).
- ☐ Production: tick PPD once `dralorenzatti`'s catalog is there.
- ☑ An abbreviation vision read no longer overrides a remembered study at the final gates (HbA1c → A1C failed after coverage and DNI, 2026-10-24).
- ☐ Load the conditional-synonym rule (ADR 0091 `requires_any`, e.g. «TG» → TGL next to a lipid profile) in staging.
- ☐ WhatsApp try: pick a practice + resume (catalog #2b) and «Quitar» a heading line (#4).
- ☑ An expired order goes to a person at the pre-write gates (2026-10-26, ADR 0104).
- ☐ Order validity days: the biochemist's days for `dralorenzatti`'s insurers (Particulares and OSDE stay blank).
- ☑ An insurer's other names in «Sigla», separated by commas (2026-10-26, ADR 0105).
- ☑ Staging `dralorenzatti` (2026-10-27): «UNIDAD CORONARIA (MÉTODO)» with «MÉTODO, UNIDAD CORONARIA, UCMQ, EMECA, AYUDA MÉDICA» and «UNIDAD CORONARIA (SIN MÉTODO)» with the same names minus «MÉTODO». Método's conditions list the rutina one study per line («Hemograma: no se paga con Método.»): a question about one study cites its line.
- ☐ Conditions of «UNIDAD CORONARIA (SIN MÉTODO)» once the biochemist answers `q-re-uc-sin-metodo`.
- ☑ Insurer charges and patient notice, stage 1 (2026-10-27, ADR 0106).
- ☑ Staging `dralorenzatti`: APRES charges (APB $25.000, material descartable $3.000) in the panel (2026-10-27, revision 22); no notice until the laboratory writes one.
- ☑ «Condiciones de atención» in the panel no longer claims the patient reads it whole (2026-10-27): its help says what reaches the patient, and the «Así lo ve el paciente» preview is gone.
- ☐ Insurer information stage 2 (rules per study) and stage 3 (final price with an insurer), ADR 0106.

### ☐ Particular prices — remaining
- ☑ A total above `particular_bonus_from` ($150.000) offers a bonificación and hands off (2026-10-26, ADR 0096 amendment).
- ☑ Coverage said before the request (e.g. a price asked «por particular») is recorded, not asked again (2026-10-26).
- ☑ A particular walk-in hears the price at the closing without asking (2026-10-26, ADR 0096 amendment). With an order, the summary and closings still quote it only when asked.
- ☑ A thank-you after a price closes in one message, with no «¿Necesitás algo más?» (2026-10-26): every bot message is billed by Meta since 2026-10-01.
- ☐ The biochemist confirms the 72 pending rows of `dralorenzatti`'s list, entered in «Configuración → Precios» (not the CSV, ADR 0097). The bot already quotes the 85 mapped rows; a consult including one of the 72 hands off (ADR 0096 amendment).
- ☐ Production: first load with `scripts.seed_practice_prices` once the laboratory has a catalog there; afterwards the panel keeps it.

### ☐ Agent reports & team notifications — Slack (ADR 0086/0095)
Operators flag the agent's mistakes from the console; the team follows them in Slack. Reports (#1) and failure alerts (#2) are built and live in staging (`#labo-reportes-staging`, `#labo-alertas-staging`).
- ☑ Anthropic refusing the account (no credits, key, model) alerts `model_account` and hands off without asking for another photo (ADR 0095 amendment).
- ☐ **Blocker — production:** channel + `SLACK_BOT_TOKEN` / `SLACK_ALERTS_CHANNEL` variables (runbook «Slack»).
- ☐ Check the first real report from the console.
- ☐ Later: report from a bubble + a «Reportes» list (#3); daily digest `#labo-resumen` for Mariano and partners (#4).

### ☐ WhatsApp numbers per laboratory (ADR 0089)
Each laboratory owns its number and shares it with our app as a Meta Tech Provider; a conversation belongs to a number and every reply leaves from it. Increment 1 built (number entity, conversations keyed by number, sends and `/reset` from the conversation's number); verified in staging.
- ☐ **Blocker — Mariano:** domain + website + email, Meta business verification, Tech Provider App Review on a new production app.
- ☐ Coexistence echoes (`smb_message_echoes`) → human control; gradual per-number enablement (#2).
- ☐ Embedded Signup v4, per-laboratory token storage (#3).
- ☐ The first laboratory's real number onboarded to production (#4).

### ◐ Study preparation (ADR 0108, 2026-10-28)
The biochemist's texts, quoted verbatim at the closing for the practices they apply to.
- ☑ `study_preparations`, «Configuración → Preparaciones», the closings, `scripts.seed_study_preparations`.
- ☑ Staging (2026-10-28): `data/study_preparations_dralorenzatti.json` loaded into `dralorenzatti` and `labdemo` (12 each: 9 with practices, 3 pending; dry run first).
- ☐ The biochemist validates the mapping and closes the gaps (validation page): micológico de pies (which practices), calcemia/calciuria (combined protocol, its own hours), coprocultivo (text cut off at «a 2-8»), urocultivo («Taparar», the «al acecho» block without its header), orina de 24 horas (orina completa instructions not sent), parasitológico (who gives the formol jar), PSA «BAIRES».
- ☐ Production: load the validated texts once production runs this code.
- ☑ Questions answered from the texts: `lookup_preparation` (ADR 0108 amendment); a study without a text still goes to a person.
- ☐ Still open: a general fasting rule (`q-re-ayuno`), the frequent questions (water, mate, usual medication) and texts for the other studies (orina completa, PTOG, cortisol, prolactina, hormones by cycle day, espermograma, hisopado de fauces) — asked to the biochemist 2026-10-28.

### ◐ Home visits (ADR 0107, 2026-10-28; live in staging)
- ☑ Insurers that book the visit themselves (#237): Método in staging.
Generic agendas (when) plus home visits (where and how much), booked by the bot; panel «Reservas».
- ☑ Agendas and bookings data, Georef, console «Configuración → Agendas», «Reservas», dossier block, the conversation flow, golden scenarios (#233–#235).
- ☑ Golden `--only` home_visit_*: 5/5 (2026-10-28).
- ☐ Tests end to end for the closing's booking (`_apply` walk-in and `process_write` order path, slot filled meanwhile → hand-off): verified by probes, not committed (native review advisory).
- ☑ Staging `dralorenzatti` (2026-10-28): «Extracciones a domicilio», Monday–Saturday one slot 07:00–11:00 (240 min), no limit, notice 1 day, window 14 days, origin Av. Calchaquí 4666 (Georef), bands 4/8/16/25 km → $5.000/$10.000/$30.000/$64.800, Método exempt and booked by Método («Con Método el domicilio lo pedís llamando al 3754-7777.»). Window and patient text follow what the laboratory tells patients today (its WhatsApp history: «de 7 a 11», «la extraccionista arma el recorrido», paid to her in cash or by transfer), chosen by Mariano over the biochemist's «7 a 12».
- ☐ Production: load the same agenda once production runs this code.
- ☐ Stage 2: reminders before the visit (Meta-approved templates).
- ☐ Later: studies at a fixed hour in a sede as another agenda kind.

### ◐ LabWin through the InterChg TXT (ADR 0109, 2026-12-16)
Orders leave as LabWin's interchange TXT: queued at the close, held without a LabWin code, numbered by us, generated and downloaded from «Archivos LabWin», imported by the laboratory. Production still writes nothing.
- ☑ Pure generator (`app/domain/labwin_txt.py`), golden file and an optional check against the local real sample.
- ☑ Queue, hold, numbering (`sucursal_virtual` / `rango_reservado`, a Postgres counter), files in the bucket, panel list and download.
- ☑ The LabWin REST API removed end to end: client, `mock_labwin`, `has_labwin_api`, `WRITES_PAUSED*`, sede `labwin_base_url` / tokens (columns dropped), the API write branch and its alert; every laboratory takes the preingreso flow (2026-12-16).
- ☑ Railway: `mock-labwin` service deleted from staging; no `WRITES_PAUSED*` / `LABWIN_TOKEN_*` variables were set on any service (2026-12-16). Staging redeployed on `main` after the workspace's usage hard limit was raised (it had been stopped since 2026-10-29).
- ☑ Golden scenarios follow the preingreso flow on labdemo: the five summary/confirmation scenarios removed, four expect the preingreso closing (4/4, 2026-12-17).
- ☐ Remove the unreachable summary step (`confirm_order`, `confirmation_summary`, READY): it changes the tool definitions, so it needs its own golden run.
- ☐ The coverage panel no longer flags an insurer without a LabWin code («Sin código LabWin»), though the export holds those orders: decide whether to show it again.
- ☐ Laboratory answers: `docs/assumptions.md` («LabWin InterChg TXT»), then `labwin_txt` in `tenants.json` for `dralorenzatti`.
- ☐ Results TXT back from LabWin (no sample yet).

### ✓ Preingreso without LabWin's API (ADR 0100, 2026-10-24; every laboratory since ADR 0109)
Until ADR 0109, `tenants*.json` carried `has_labwin_api` (production `dralorenzatti`: `false`); the write was `has_labwin_api and not paused` (the brake, ADR 0101). A laboratory without the API gets the gate tables from Postgres (imported catalog as `Nomen`, `ObraSoc` from the coverage config, empty `Medicos`), a preingreso closing instead of «quedó registrada», and a `PREINGRESO` case in the panel group «Para cargar en LabWin», closed with «Finalizar → cargada a mano + protocolo» (ADR 0065).
- ☑ An insurer without a LabWin code no longer hands off a preingreso (2026-10-26, ADR 0100 amendment); with the API it still does. Staging `dralorenzatti` now runs without the API, as production does.
- ☑ Without the API the bot no longer asks for the DNI (2026-10-26, ADR 0100 amendment); one read from the order is kept.
- ☑ Without the API the patient confirms nothing: no summary, straight to the preingreso closing (2026-10-26, ADR 0100 amendment).
- ☒ Dropped (ADR 0109): flipping `has_labwin_api` when a laboratory gets the API module — the flag and the API path are gone.
- **Open operational question (Mariano):** when reception loads the order (on reaching the panel, or when the patient shows up?). The patient is told to come to the sede; nothing is re-sent when the protocol is entered.

---

## Open gaps (still true on main)

- ☐ **T7 — Watchdog:** nothing notices conversations stranded in non-terminal states (`state_changed_at` idle). `QueueWatch` (ADR 0095) is a first piece.
- ☐ **Mostrador 0.5 — out-of-hours / deferred resume** after a derive.
- ☐ **Queue window:** the unfiltered queue shows the 50 conversations with the latest activity; an old «Necesitan persona» falls off after 50 newer ones (the filter still finds it).
- ☐ **Studies with a set draw hour:** weekdays per study are done (ADR 0074); some studies must be drawn at a fixed hour (to be listed by the laboratory, likely a studies-sheet column). Today «¿cuándo puedo ir?» answers only the sede hours.


### ☐ Engineering gaps (2026-10 external audit — verified, pending triage/fix)
From the read-only external audit at e6c7899 (8 zone auditors + adversarial refuters; Engram topic `audit/external-2026-10`). Second-agent verified; not yet fixed. Confirm each before fixing.

**Critical**
- ☑ **DRY_RUN fake closing** (fixed 2026-10-24, ADR 0100): the closing now follows the write (`will_write = has_labwin_api and not paused`); with nothing written the patient gets the preingreso closing, never «quedó registrada», and the case waits for reception in `PREINGRESO`.
- ☑ **verify-before-retry** (fixed 2026-10-24, ADR 0102): the DNI POST and lookup use `TipoDoc "0"`; retries require `State: "Ok"` and exactly one protocol matching patient identity and the complete determination set. Missing, ambiguous, or malformed evidence stops before another POST and hands off. The mock now dates protocols in the current UTC window. Real-LabWin acceptance of POST `TipoDoc` and idempotency remain open assumptions.
- ☐ **Vision abbreviation beats name:** a read abbreviation is matched as a LabWin `Abrev` before the name (`gates.py:405-409`); HCG collision (named in ADR 0071).
- ☐ **confirm_order has no code-side affirmative check** (`tools.py:850-897`, model-dependent); a `[confirm_order, record_field]` order writes the old DNI.

**High**
- ☐ Multi-photo loss (`engine.py:221,243`).
- ☐ WRITING inbound marked handled with no later turn (`engine.py:216-226`).
- ☐ `ObraSoc` code not name-checked (`gates.py:490-499`).
- ☐ Insurer char-prefix false match OSPE → OSPECON (`coverage.py:79-89`).
- ☐ Global synonyms overwrite/delete other labs + username leak (`practice_aliases.py:129-201`, `admin/practices.py:328`).
- ☐ `seed` re-enables the env admin on every deploy (`operators.py:132-138`).
- ☐ admin-ui: stale detail under a new header, 50-row queue window, no notifications in a hidden tab (`Console.tsx`).

**Testing debt:** the full test suite (5263 lines) was deleted in `7a7065c` (2026-08-22); 79 remain, none on gates/matchers/confirm guards.

---

## Production blockers (checklist before go-live)

- ☐ Import obras sociales into **production** before it receives the Configuration-panel code (PR #72).
- ☐ LabWin: the laboratory's answers on the InterChg TXT (numbering, `Mutual` codes, defaults) and a first import tested at the laboratory → **LabWin through the InterChg TXT** (above).
- ☐ **WhatsApp numbers per laboratory** (above): own number, coexistence, Meta Tech Provider App Review.
- ☐ **Validated studies sheet** from the laboratory, and **load the synonyms** (`scripts.seed_practice_aliases`) — without them a bare TSH/PSA goes to an operator.
- ☐ **Slack** production channel + variables (reports and alerts).
- ☐ **Particular prices** production load.
- ☐ **T7 watchdog** and **out-of-hours (0.5)**.
- ☑ **`DRY_RUN` closing gate:** fixed 2026-10-24 (ADR 0100, and ADR 0101 removed the flag entirely) — the closing follows the write, a laboratory without the API takes the preingreso path, and the developer brake no longer reaches a patient.

---

## Not started (design only)

### ☐ F4 — Invoice & payment link
Extension points ready: reserved FSM states (`ESPERANDO_PAGO`, `PAGO_CONFIRMADO`), `orders.payment_status` / `orders.invoice_ref`, generic WhatsApp document sending. **Do not implement Mercado Pago or invoicing.** Adding payments later must need no schema migration and no FSM change — only filling the extension points.

### ☐ F5 — Results over WhatsApp
Results via `/novedades` and/or document lookup; identity validation (document + partial phone match); PDF delivery (`PDFBase64`) only for `Completo` protocols; fan-out across sedes per `docs/assumptions.md` #1.
