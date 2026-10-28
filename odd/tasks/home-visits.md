# Home visits (extracción a domicilio)

Objective: a patient asks for a home extraction, gives an address, and hears the laboratory's rules and a
code-computed price and books a free slot; the laboratory configures generic agendas in «Configuración → Agendas». Branch `feat/home-visits`
(worktree `../labo-agent-home-visits`, from origin/main 0641ad2). Delivery: stacked-to-main, squash. Test runner: `uv run --group test pytest -q`;
golden `--only` with OK.

## Specs

- **S1** (source). The biochemist, `q-pac-domicilio` (2026-10-24): «Lo idea seria fijar un precio por kilometro para
  calcular el monto total. Idealmente que las cuentas den similar a los precios que se estan pasando actualmente.
  Anticipacion con un dia de antemano es suficiente. Domicilios de Lunes a Sabados de 7am a 12 del mediodia. Los
  pacientes de "Metodo" no pagan absolutamente nada.» Prices the desk quotes today: Quilmes $5.000 a $10.000,
  Avellaneda $30.000, CABA $64.800. Mariano, 2026-10-27: «Me gustaria tener esto lo mas completo posible desde el
  vamos. Incluido una pagina de configuracion de los parametros de Domicilios en la Consola del Laboratorio.» And
  (L5): «tenemos que tratar de hacer una solucion lo mas "generica" posible y luego bueno.. adaptarnos a cada
  laboratorio con sus particularidades.»
- **S2** (agendas, generic). A laboratory has agendas, edited by its admin in «Configuración → Agendas» (reads for
  every operator). An agenda answers *when*: name, kind (home visit now; other kinds later), active, slot duration
  in minutes, notice in days (the biochemist's «Anticipacion con un dia de antemano»: 1 = from tomorrow, whatever
  the hour today; not a reminder), availability window in days, and weekly rows «día / primer turno / último turno /
  lugares por turno» (several rows per day allowed; places empty = no limit, L7), plus a short text
  quoted verbatim to the patient (principle 4). Slots start at «primer turno» and step by the duration up to
  «último turno». Anchor: AsisteClick «Agendas» (L5), Calendly/Cal.com event types (minimum notice, date range,
  seats); sources cited in the ADR.
- **S3** (bookings). A slot holds as many bookings as its places (no limit when empty). Code computes the free slots (inside notice and
  window, minus full ones) and the bot offers only those. The booking is made when the patient confirms the
  request; capacity is re-checked under a lock, and a slot filled meanwhile is never overbooked (the bot offers
  the next free ones). An operator can cancel or move a booking from the panel.
- **S4** (home visit, on a home-visit agenda). Answers *where and how much*: the address visits leave from,
  normalized and located by Georef when saved (the page shows the result); distance bands «hasta N km → $ precio»
  in whole pesos (the last band is the maximum distance); insurers whose patients pay nothing (picked from the
  coverage list). Shown in the
  same agenda page, in a «Domicilio» section.
- **S5** (address). Mariano: «El paciente dira la direccion de su domicilio, para que la extraccionista luego sepa a
  donde ir. Y en base a esa direccion debemos calcular de alguna forma a cuantos km del laboratorio se encuentra. O
  a lo sumo en que localidad, para luego mapear el precio.» Chosen: «Dale, vamos con la 2» = Georef (the Argentine
  state's address API: free, no key) normalizes the address and gives its coordinates; the bot reads the normalized
  address back and the patient confirms it. Floor, apartment and directions are kept as the patient writes them.
  Georef needs the partido apart (L9): the bot asks street + number and the locality; code resolves the locality to
  its partido (Bernal → Quilmes; CABA as a province). An address Georef lacks falls back to the locality's centroid
  (Mariano: «O a lo sumo en que localidad»), keeping the patient's written address. An unknown locality is asked
  again, like any field that does not validate, and hands off when the attempt budget is spent (L14); Georef down →
  hand off; the patient never hears why (no internal gaps).
- **S6** (price). Mariano chose distance bands («B», L8): code computes the straight-line distance from the S4
  address and takes the price of the first band that reaches it. Beyond the last band the bot says the laboratory
  does not reach that address. A patient of an S4 insurer pays $0. No bands configured → hand off to quote.
  Assumption: km shown with one decimal. The model never writes an amount (principle 1); the price is code's text.
- **S7** (conversation). The bot recognizes a home-visit request, cites the agenda's text, asks for the address,
  offers free slots and records the chosen one, besides what any request needs (order, coverage, DNI); a home visit
  needs no sede. The appointment rule («No hace falta turno…», no «turno»/«cita») gets an explicit exception for
  agenda bookings. The confirmation summary and the closing include address, slot and price. A laboratory without
  an active home-visit agenda keeps today's behavior.
- **S8** (panel). The conversation's dossier shows the booking: normalized address, floor/apartment, directions,
  slot, km and price, with a map link. A bookings view lists each agenda's bookings by day (what the extraccionista
  needs to plan the route), with cancel and move. Assumption: the map link is a plain maps URL from the
  coordinates, no API.
- **S9** (not in scope). Reminders: Mariano «Sisi, recordatorios para una segunda etapa.» (they need Meta-approved
  templates). Mariano: «De lo del alta en labwin del domicilio olvidate.» — no DOM practice or Origen in the LabWin
  write; the order is written as today. Also out: in-lab agendas in the bot (studies at a fixed hour, later), road
  distance, holidays, buffer, start minute, slots per page, time zones (Argentina only).
- **S10** (data). dralorenzatti: one home-visit agenda, Monday–Saturday, one slot 07:00–12:00 (duration 300),
  no place limit, notice 1 day, bands from today's prices (L7–L8): hasta 4 km $5.000, hasta 8 km $10.000, hasta 16 km
  $30.000, hasta 25 km $64.800; Método pays nothing. labdemo: demo values for golden.

- **S11** (insurer schedules the visit, 2026-10-28). The laboratory's real conversations (artifact «Domicilios en
  WhatsApp», 325 episodes): a Método patient is told «PARA TURNO CON METODO DEBE LLAMAR AL 3754-7777» (143 of 217
  Método episodes); Método books and cancels the visit. Asked «¿Para las obras sociales que agendan el domicilio por su
  cuenta, como Método, querés que el bot no reserve y le diga al paciente que pida el turno a su prestador (configurando
  ese texto, como «llamá al 3754-7777»), pero igual le informe la preparación y lo que no le cubre?», Mariano: «Si».
  A home-visit agenda lists insurers that schedule the visit themselves, each with a text quoted verbatim; for their
  patients the bot asks no address or slot, books nothing, cites that text, and the request goes on as usual
  (coverage, order, closing); preparation follows today's rule (ADR 0077).

## Tasks

| ID | Specs | Route | Status | Commit |
|----|-------|-------|--------|--------|
| T1 | S2, S3, S4, S5 | inline | ☑ data model + migration, repositories, Georef provider, admin API, permission tests; verifier: 2 blockers (address in httpx logs, odd `ubicacion` → 500) fixed in d19d6f4, recheck PASS | 78fcec4, d19d6f4 |
| T2 | S2, S4 | delegated (parallel with T3, disjoint surface admin-ui/) | ☑ console «Configuración → Agendas»: list + editor; npm build OK (parent re-ran), react-doctor 0 errors (full scan) | 9cf7451 |
| T3 | S3, S5, S6 | inline | ☑ free slots, booking under lock, moves, `locate`, price, renamed insurers stay exempt; verifier: concurrency PASS, 1 blocker (old case's booking in the detail) fixed 243d0c2, recheck PASS | 2434917, 243d0c2 |
| T4 | S8 | backend inline; UI delegated (parallel with T5) | ☑ API (6a96047) + «Reservas» day view and dossier block (be3de74); build OK, react-doctor 0 errors | 6a96047, be3de74 |
| T5 | S5, S6, S7 | inline | ☑ (verifier PASS after cbf6d18) form fields, tools (home_visit, locate_address, address, address_confirmed, slot), prompt section only with an agenda, summary/closings, booking in the closing tx; agenda sede (API + console picker); 17 desk tests; suite 290 | bb55c4f |
| T6 | S5–S7 | inline | ☑ 5/5 passed (40 model calls, Mariano's OK 2026-10-28); two hint fixes after reading the transcripts | 3064f4a |
| T7 | S1–S10 | inline | ☑ docs (#235); staging dralorenzatti agenda loaded 2026-10-28 | #235 |
| T8 | S11 | inline | ☑ agenda field + console, desk skips address/slot and booking and cites the text once (closing carries it); the agenda's text (the lab's window) stays; suite 303; golden `home_visit_insurer_schedules_it` PASS (Mariano's OK) | 986398c |

Route evidence: no Writer trigger yet (each task depends on T1; T3 and T4 could run in parallel once T1 lands —
re-evaluate then). High-risk: T1 migration (item 1), T3 booking capacity under concurrency (item 4): one independent
verifier each after their checks. Forecast: well over 400 authored lines → slices: PR 1 = T1+T2 (agendas data +
console), PR 2 = T3+T4 (bookings, Georef, panel), PR 3 = T5+T6 (patient); docs alongside each, T7 closes.

## Log

- **L1** (2026-10-27, Mariano): «Sigamos con la validación de la bioquímica (labo-agent), ítem 6: extracción a
  domicilio. Retomá con mem_context y el tema de Engram «labdemo/biochemist-validation/item-6-domicilio» (resumen de
  sesión del 2026-10-27). Planificalo conmigo antes de escribir codigo.»
- **L2** (2026-10-27): `q-re-domicilio-km` still unanswered (95 answers). The desk never mentions home visits today
  (generic hand_off). Nomenclator has DOM «DOMICILIO EXTRACCION A» (Lu–Vi); dropped by S9.
- **L3** (2026-10-27): Google Maps checked (10,000 free events/month per API, billing account required); Georef
  probed live: `/direcciones` returns the normalized address, localidad and lat/lon; rate limit 200/s shared, no key.
- **L4** (2026-10-27): plan shown to Mariano; waiting for OK on the assumptions in S2, S4, S5, S7.
- **L5** (2026-10-27, Mariano, with two AsisteClick screenshots of «Agendas / Extracciones a Domicilio»: duration,
  notice in hours, availability window in days, weekly rows day / first slot / last slot / places per slot,
  reminders): «tenemos que tratar de hacer una solucion lo mas "generica" posible y luego bueno.. adaptarnos a cada
  laboratorio con sus particularidades. Pero no quisiera empezar con algo demasiado custom como esto de entrada y
  luego tener que rehacerlo cuando lleguen mas laboratorios.» Proposed: generic Agendas (bookable slots with
  capacity), home visit = an agenda plus address/distance/price. Mariano: «Sisi, recordatorios para una segunda
  etapa.» Specs S2/S5/S6 to be rewritten once he confirms the agenda vs home-visit split.
- **L6** (2026-10-27): agenda (*when*) vs home visit (*where and how much*) explained; Mariano: «Dale». Specs
  rewritten (S2–S10, T1–T7); waiting for OK to start T1.
- **L7** (2026-10-27, Mariano): «La bioquimica no quiere un limite dirario de domicilios.» / «lo del preaviso no se
  que es, si es el recordatorio, no lo tengamos por el momento.» / «Y el precio por km calculemoslo en base a los
  precios que tiene el laboratorio hoy por hoy.» → places per slot optional (empty = no limit); notice explained as
  her «Anticipacion con un dia de antemano» (not a reminder), configurable in days (1 = from tomorrow). Calibration
  (Georef, straight line from AV CALCHAQUI 4666, Quilmes): Quilmes Oeste 3.3 km, Quilmes centro 5.5, Bernal 6.3,
  Avellaneda 11.6–14.6, CABA 20.6 (Obelisco)–23.1 (centroid). Today's prices per km: Quilmes ≈ 1.5–1.8k, Avellaneda
  ≈ 2.3k, CABA ≈ 2.9k — convex, no single rate reproduces them; asked Mariano: one rate vs distance bands.
- **L8** (2026-10-27, Mariano): «B» = distance bands (hasta 4 km $5.000, 8 km $10.000, 16 km $30.000, 25 km
  $64.800 for dralorenzatti). Specs S2, S3, S4, S6, S10 updated; all product decisions closed; starting T1.
- **L9** (2026-10-27): Georef probes: free text ignores the locality («Rivadavia 12000, CABA» → Cañuelas…); with
  `departamento` (Quilmes, Avellaneda, Lanús, Berazategui) or CABA's `provincia` it finds them; gaps exist («Zapiola
  100» Quilmes, «Bartolome Mitre 800» Lanús → 0). S5 updated: ask locality apart, fall back to its centroid. Georef
  provider moves to T1 (the origin address is located on save).
- **L10** (2026-10-28): T1 committed 78fcec4 (1079 lines incl. ADR 0107, database.md, feature doc: the schema and its
  API are one unit). Tests written after the code (no RED observed). `/reset` now deletes bookings before requests
  (golden uses it). Exempt insurers: the console flags a key no longer in coverage (name null); following coverage
  renames is T2. RDD assess: high (item 1 escalated) → independent verifier, then native review.
- **L11** (2026-10-28): T2 delegated to a writer (Writer trigger: parallel units with disjoint surfaces, admin-ui/ vs
  backend) while T3 ran inline. T3 committed 2434917: `free_slots`, `book` (advisory lock 107; a request booked again
  moves, the old booking cancelled), `quote` (bands, exempt), `locate` shared with the console; coverage renames
  rewrite exempt keys inside the rename's transaction (dry run untouched).
- **L12** (2026-10-28): T1 verified (recheck PASS). T2 writer done (9cf7451). T4 backend committed (6a96047: `/admin/bookings`
  for every operator; moving takes a free slot under the lock; no patient message). Slices: PR 1 = 78fcec4…d19d6f4
  (data, Georef, slots, bookings, price), PR 2 = 6a96047…9cf7451 (bookings API, console page), PR 3 = panel UI + desk +
  golden + docs. Next: T3 verifier (item 4) in background; T4 UI writer ∥ T5 inline.
- **L13** (2026-10-28): T5 design (explorer map): a home visit takes its agenda's sede (LabWin's write needs one;
  console picker when there are several); consent is the confirmed address + tapped slot on every path; the slot is
  booked in the closing's transaction (`_apply` walk-in, `process_write` order), and a slot filled meanwhile hands
  off. Prompt section only when an agenda is active (prompt unchanged otherwise, tested). Golden scenarios ready
  (agenda active only during them). Docs written. Pending: golden run (OK), feature-end verifier, native review,
  push/PRs (Mariano).
- **L14** (2026-10-28): T5 verifier: concurrency (item 4) and shared code (item 3) PASS; blockers: (1) the sede could
  change during a visit (order to another sede than the booking) → `record_field sede` refused while a home visit is
  on; (2) S5 said an unknown locality hands off, the code asks again → S5 amended (a typo should not send the patient
  to a person; budget 3 then hand off), told to Mariano. Advisory done: tools are byte-identical without an agenda
  (`tool_definitions`). Native review of slice 1 approved; its advisories fixed in 6e056fa.
- **L15** (2026-10-28): Mariano «Si» to golden --only home_visit_*: 5/5 passed, 40 model calls. Transcripts: out of
  reach said «no llegamos» twice (model + code) next to the agenda's hours; after a list pick the bot still asked «¿Es
  correcta esta dirección?». Hints fixed (agenda text dropped when out of reach; list pick = confirmed, go on) —
  re-run of those two scenarios offered to Mariano.
- **L16** (2026-10-28): native review slice 3 (base be3de74, lenses risk/resilience/reliability), consent granted,
  APPROVED and acknowledged. Advisories: write-before-book (order written, slot gone → hand off: accepted, principle
  3), legacy agendas without sede (none exist), untested end-to-end closing bookings (roadmap item), check_sede test
  added, notice>window on existing rows (none exist). Slice 2 assess: medium, under budget, no review due.
- **L17** (2026-10-28, Mariano «Si»): stack rebased on origin/main (cd2c85b, #232; no migration/ADR clash), pushed,
  PRs #233 (data, base main) → #234 (panel) → #235 (desk + golden + docs), each `size:exception` (1,716 / 2,517 /
  1,822 lines; one slicing pass, cohesive units). Merge only on Mariano's explicit OK, squash, retargeting the next PR
  before deleting its base.
- **L18** (2026-10-28): Mariano «mergea en orden» → #233, #234, #235 squash-merged (b72a498, cea1efd, 91e3a99).
  Mariano «hacelo vos desde chrome o por sql» → staging `dralorenzatti` agenda created through the console API from his
  admin session in Chrome (id f39963f9…), checked in «Configuración → Agendas». Window 14 days and the patient text
  («Hacemos extracciones a domicilio de lunes a sábados, de 7 a 12 del mediodía. Pedilas con un día de
  anticipación.») are ours, to confirm with the laboratory. Feature closed; open follow-ups live in the roadmap.
- **L19** (2026-10-28): real-conversation analysis (no code): Método books with its provider; window in practice
  7–11; payment to the extraccionista (cash or transfer); preparation in ~180 episodes; bands match except Florencio
  Varela ($15.000 at ~5 km). Mariano «Si» to S11. Window and payment text wait for the biochemist (not changed).
- **L20** (2026-10-28): golden for S11 passed but the walk-in closing repeated the insurer text and the agenda's
  hours; fixed (citations filtered), re-run PASS. Next: PR, then staging config: Método in `insurer_scheduled` with
  «Con Método el domicilio lo pedís llamando al 3754-7777.»
- **L21** (2026-10-28, Mariano): «la cobertura (Metodo) es quien agenda la visita, osea es un requerimiento del
  paciente que se contacte con su cobertura para Metodo. Pero el horario sigue siendo esa franja que ofrece el
  laboratorio.» → the agenda's text is cited again for insurer-booked visits; only the duplicated insurer text stays
  removed.
- **L22** (2026-10-28): #237 merged (8092001) and deployed. Mariano chose «Según la práctica» over waiting for the
  biochemist: staging agenda updated through `railway ssh` (console session had expired), validated with the domain
  models — slot 07:00 for 240 min (7–11), patient text «Hacemos extracciones a domicilio de lunes a sábados, de 7 a
  11. La extraccionista arma el recorrido del día, así que no hay una hora exacta. Se abona a la extraccionista, en
  efectivo o por transferencia. Pedilas con un día de anticipación.», Método in `insurer_scheduled`. Window 14 days
  and bands unchanged (Florencio Varela kept). T8 ☑. Feature closed; open follow-ups live in the roadmap.
