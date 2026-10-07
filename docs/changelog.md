# Changelog

One entry per merged change, newest first: what changed for the patient, the operator or the developer, with its ADR or PR. Patient-facing wording is quoted in Spanish, as sent. The fine-grained status of each track lives in `docs/roadmap.md`; `AGENTS.md` keeps only the coarse pointer.

Closing a change: add a line here, tick the roadmap, write an ADR if the decision is not trivial, and update every doc that describes what changed (checklist in `AGENTS.md` → Modo de trabajo). Touch `AGENTS.md` «Estado actual» only when the big picture changes.

## 2026-10-06

- **Configuration behind a gear (ADR 0082):** the console header loses its «Conversaciones · Configuración» tabs; a gear icon next to the theme toggle opens configuration, which has its own section nav («← Conversaciones», Obras sociales, Prácticas, Nombres recordados — beside the page on wide screens, on top on narrow ones). «Nombres recordados» moves to its own page (`#/config/nombres`). First increment of the console redesign agreed on a Claude Design canvas.
- **Tidier «Resolver prácticas»:** each line is a card with its name, why it is pending and «Quitar» as a button («Deshacer» once removed); the nomenclator search folds behind «Buscar otra práctica» while there are candidates; «Recordar para próximas órdenes» (was «Usar siempre esta») shows once something is ticked; one-line intro; the button says how many lines are left («Falta 1 renglón») until it can «Continuar con el paciente».
- **No order validity in the closing:** «La orden tiene una validez de N días.» (from the coverage list's «Vencimiento de la orden») is no longer appended once the order is registered. The coverage lookup no longer hands it to the model either; the column stays in the list (panel and import) only.
- **Study names as the patient reads them (ADR 0081):** the summary and the closings list a study of several practices once, as written («Urocultivo», not its three parts), one per line when there are several, in reading order and sentence case («COLONIAS RECUENTO DE» → «Recuento de colonias», «ACIDO URICO» → «Ácido úrico»; acronyms like «TSH» stay). «Días para …» names the same studies.
- **Dossier by topic (ADR 0080):** the dossier reads Paciente · Cobertura · Estudios · Alta en LabWin, with what asks for the operator on top and the patient's name as its title. «Estudios» shows each line of the order and the LabWin practices it became («UROCULTIVO → RDC · TIP · ATB», the other three lines «Ya incluida»). The detail endpoint returns it composed (`dossier`, `app/admin/dossier.py`); What the open request still needs shows as «Falta»; illegible fields are named. «Pedido», «Orden» and «Lectura» are gone.
- **«UROCULTIVO» remembered in staging:** the order that handed off earlier that day now goes through (protocol 990004 on the mock).
- **Code docstrings match the tools engine:** module and class docstrings no longer point at the deleted `services/inbound.py`, the scratchpad, `decide()`, «F3.5» or the Haiku/Jev-only `turn_debug`; `resolve_insurer` names `chat_insurer` (ADR 0078) instead of «asks open». Comments only, no behaviour change.
- **PDF orders verified on staging:** a real PDF order over WhatsApp was read end to end (ADR 0075).
- **Agent docs:** `AGENTS.md` «Estado actual» trimmed to a coarse pointer; its history moved here. New `docs/adr/README.md` (ADR index with status), `docs/glossary.md` (Spanish domain terms ↔ code), `docs/runbook.md` (staging ops without pasted secrets, golden, panel screenshots). `docs/architecture.md` «How it works today» folds the practice, coverage and closing ADR chains into their current rules. A fix or feature now closes with every doc that describes it updated in the same PR. Stale references to the studies CSV, preparation and Jev removed (ADR 0001 amendment).
- **A study can be several practices (ADR 0079, #103):** «UROCULTIVO» = RDC + TIP + ATB (confirmed by the laboratory). Remembered studies hold several practices (migration); «Resolver prácticas» ticks one or several per line; «Nombres recordados» adds a study without a case; an ambiguous line the order already covers takes that practice (TIPIFICACION under UROCULTIVO → TIP). Pending: remember «UROCULTIVO» in staging.
- **Remove a practice line (#102, ADR 0071/0073 amendments):** each line in «Resolver prácticas» has «Quitar» (a heading like «UROCULTIVO» over its parts); a removed line leaves the request and is not checked again, and the summary lists each practice once. The matcher reads «RTO» as «recuento» and accepts the same words in another order («RTO DE COLONIAS» → COLONIAS RECUENTO DE).
- **Panel and welcome tidy-up (#101, #104):** a blank line between the welcome's paragraphs. The thread renders WhatsApp bold (`*…*`); «Pedido» names the unread lines («Sin leer: 2 renglones de la orden»); the dossier no longer shows practice findings (they are in the practice picker). The tab title is fixed («Labo — Consola»).
- **Tap-to-answer options (ADR 0078, #94–#98):** an insurer that does not match exactly → a WhatsApp list with the sheet rows containing its words («farmacéuticos» → AMFFA) + «Ninguna de estas»; with none, «no la encuentro…» + the credential + particular (never «no trabajamos»). Buttons for order yes/no, sede (the `ask` tool) and «¿Confirmás el alta?». A tap arrives as text. The list's question is «¿Cuál de estas es la tuya?»; an accepted insurer is named. The panel's «Probar» shows what the bot does (`chat_insurer`).
- **An exact name still lists its rivals (ADR 0078 amendment, #96):** an insurer written by its exact name still shows the list if another row shares its rarest word («empleados de farmacia» → ADEF + FATFA); the acronym and a tapped option settle directly.
- **Buttons without `ask` (ADR 0078 §5, #97):** when the model asks about the order or the sede without calling `ask`, code adds the buttons from the final question and the missing field.
- **Stale taps (ADR 0078 §2, #99):** a «Sí, confirmo» tapped on an earlier summary no longer confirms the new one; the tapped message is stored (`messages.reply_to_wa_id`) and the bot asks about the latest.
- **Studies not in the catalog (#93):** an order with studies outside the catalog → «Leí la orden. Algunos estudios los tiene que revisar una persona del laboratorio…», without naming them (doctor's shorthand read back long and technical); the operator sees them in the dossier. Without an order the bot still names the study the patient wrote.
- **Welcome before the model (ADR 0072 amendment, #100):** the welcome goes out as soon as the first message arrives; a bare greeting gets the whole welcome with no model call. First reply in ~3 s instead of 7–15 s.
- **Read ack and deferred writing notice (#92):** after reading the order the bot opens with «Listo, ya leí tu orden.» and asks for the next field. «Perfecto, estoy registrando la orden…» goes out only if the alta is still running 8 s after the «sí»: it is enqueued deferred and the write outcome cancels it if still pending (`cancel_pending_notice`).
- **No study preparation (ADR 0077, #91):** `studies_mock.csv` (invented, unvalidated), the `preparation` tool and the closings' «Para venir:» block are deleted. A fasting or preparation question hands off. Pending: the laboratory defines the source.
- **Summary shows the full DNI (#91, ADR 0059 amendment):** «DNI: 39.339.557»; particular coverage is written «Particular» in the summary and the closing. The model still gets only `dni_last4`.
- **Panel thread follows the last message (#91):** it no longer pins the patient's last message at the top with blank space below.
- **Days and turnaround (ADR 0074):** closings and «¿cuándo puedo ir a hacerme X?» say the days the studies are done (crossed with the sede's hours, only when narrower; per study when they share no day) and «Resultados: en N días hábiles» (the largest; nothing if one is missing). From the catalog, in every environment. Pending: studies drawn at a set hour.
- **Operator picks the practice (ADR 0073):** a study with several possible practices (with or without an order) hands off; in the dossier an operator picks one per line (candidates + search), may tick «Usar siempre esta» (listed under «Prácticas»), and the bot resumes on its own inside WhatsApp's 24 h window (else when the patient writes).

## 2026-10-05

- **One question per message (#90):** first the order, then the sede, and so on. After reading the order the bot does not list what it read; it asks for the next field (studies go in the summary). An order saying «Consumidor(es) final(es)» = particular. A coverage read off the order that is not in the sheet is asked for without saying it could not be read.
- **Reading orders (ADR 0076, #89):** on pre-printed forms only marked studies count (cross, tick, filled circle), plus handwritten ones as their own entries; run-on studies are split one by one. A doubtful box or an unsplittable stretch → `unread_practice_count`. Vision moves to Sonnet 5 at low effort: same cost, half the latency, and it reads correctly the orders 4.5 misread. Pending: confirm with the laboratory that «Colesterol / LDL / HDL / Triglicéridos» arrives as four studies.
- **Orders as PDF (ADR 0075):** a PDF order is read like a photo (same «Recibí tu orden.» ack, read and turn); a photo sent as a file counts as a photo. The panel's «Orden en PDF» opens the file. Pending: try a real PDF over WhatsApp on staging.
- **Practice catalog (ADR 0071):** panel «Configuración → Prácticas» = the laboratory's catalog (LabWin export: abbreviation, name, realization days, turnaround), importable by CSV/Excel; outside production, with the mock and with rows, it is the bot's Nomen (replaces ADR 0069). The matcher never picks among several practices: it hands off as ambiguous with candidates («Amilasa», «Chagas»). Staging has the real catalog imported (1553 practices).
- **Code-owned welcome (ADR 0072):** «👋 ¡Hola! Soy {assistant_name}…» (`assistant_name` per tenant in `tenants.json`); a bare greeting gets one bubble ending «¿En qué puedo ayudarte? 😊»; a request gets the welcome apart and then the answer. The bot may say it is an AI.
- **Every question answered:** a message with several questions is answered whole; «¿cuándo puedo ir?» = hours. Quoted texts go before the bot's final question.
- **Order studies checked on read (ADR 0070):** an order photo with a study not in Nomen hands off when it is read (not after asking the sede; since 2026-10-06 without naming the studies); production only reports. The bot no longer says «quedó anotado» before the alta.

## 2026-10-02

- **Closing layout:** «quedó registrada» / «Acercate a» as bullets: protocol in bold, studies, coverage, sede with address and hours; then validity. (The «Para venir:» preparation block was removed on 2026-10-06, ADR 0077.)
- **Particular from the order; tool markup never sent (PR #76):** an order saying «PARTICULAR» = particular (unless the patient names another coverage); with an order, the bot first asks only for the photo, and coverage and DNI come from it. «¿En qué te ayudamos?» only if the patient only greeted. A reply that writes a tool call as text (`<invoke…>`) is never sent: the step is retried or the case hands off.
- **Practice spelling (ADR 0068):** «epatograma», «orina completo» match on their own (chat and photo); a typo returns `did_you_mean` and the patient confirms. `lookup_coverage` without an insurer answers «¿hacen X?»; the summary shows Nomen names.

## 2026-09-28

- **Coverage in Postgres (ADR 0067, PR #72):** insurers per laboratory with revisions. Panel «Configuración»: edit, import (Excel/CSV/Sheet link with preview), export, «Probar» and history with restore; only `admin` writes. The bot no longer reads the Sheet: each environment is imported as soon as it is deployed; staging imported 2026-09-28 (87).

## 2026-09-23

- **Panel theme (ADR 0066):** lime only as an accent over paper neutrals; queue, thread, dossier and login polished with shadcn.
- **Finalizar (ADR 0065, T6/D3):** closes a handed-off or taken case with an outcome (loaded by hand + protocol, resolved without alta, discarded) in `case_resolutions`; no patient message.
- **Dependencies (ADR 0064):** pinned in `uv.lock` (`uv sync`), Python 3.13 everywhere, langfuse `>=4,<5`.
- **Golden conversations:** `python -m scripts.golden` (outcome-graded, real model + mock). Run when touching the prompt, the tools or the engine, after asking: they cost credits.
- **LabWin write from the new engine (ADR 0063):** confirmation → `POST /Pacientes` with a `started` audit first (a re-run verifies before creating) → «quedó registrada» closing with the protocol. «OSDE 210» matches OSDE.
- **Order photo in the new engine:** ack template, vision stores only `orders` and schedules a turn; the turn records the read and the model continues. Unreadable → another photo; twice → a person.
- **New engine on WhatsApp:** `app/services/desk/engine.py`, prompt `app/prompts/desk.py`, Sonnet 5 + tools. Deleted `decide()`/compose/scratchpad/interpret, Jev and replay.
- **Desk foundations:** form (`app/domain/form.py`), tools and templates (`app/services/desk/`), LabWin table cache.
- **Turn runtime:** the webhook stores the message and schedules the turn in one tx (no `BackgroundTasks`); a burst = one turn; outbox with a lease, concurrent and ordered per conversation. Fixed B1 (`RecordingLLM` via `ContextVar`).
- **Turn runtime schema:** version, `handled_at`, outbox lease, confirmation guards; tenant `labdemo`.
- **Local dev (ADR 0062):** Postgres via `docker compose up -d`; `anthropic` SDK pinned to 1.x.
- **Redesign approved (ADR 0061):** one Sonnet 5 call per turn with tools, a single form in `requests`, templates for messages with consequences, a leased turn queue. Replaces `decide()`/compose/scratchpad.

## Until 2026-09-21

The «mostrador» pipeline (`decide()` + compose + scratchpad, ADR 0029–0060), replaced whole by ADR 0061. The copy and policy decisions of those ADRs still hold where ADR 0061 does not touch them («quedó registrada» closing, «¿Confirmás el alta?», no order = come to the sede, exact/prefix insurer match). See `docs/adr/README.md`.
