# ADR 0107 — Agendas and home visits

**Date:** 2026-10-28 · **Status:** accepted (stage 1 implemented; reminders are stage 2)
**Builds on:** ADR 0061 (the model talks, code keeps the form), ADR 0096 (prices are code's text), ADR 0067
(coverage in Postgres)

## Context

The biochemist, asked how home extractions should work (`q-pac-domicilio`, 2026-10-24): «Lo idea seria fijar un
precio por kilometro para calcular el monto total. Idealmente que las cuentas den similar a los precios que se estan
pasando actualmente. Anticipacion con un dia de antemano es suficiente. Domicilios de Lunes a Sabados de 7am a 12 del
mediodia. Los pacientes de "Metodo" no pagan absolutamente nada.» The desk quotes today Quilmes $5.000 a $10.000,
Avellaneda $30.000, CABA $64.800. The bot only handed these requests off.

Mariano wanted it complete from the start, with a console page, and generic: «tenemos que tratar de hacer una solucion
lo mas "generica" posible y luego bueno.. adaptarnos a cada laboratorio con sus particularidades. Pero no quisiera
empezar con algo demasiado custom como esto de entrada y luego tener que rehacerlo cuando lleguen mas
laboratorios.» He showed AsisteClick, where «Extracciones a Domicilio» is one of several «Agendas»: duration, notice,
availability window, and weekly rows «día / primer turno / último turno / lugares por turno».

That is the standard booking model. Cal.com's event types carry a minimum notice in minutes, hours or days
(https://cal.com/help/event-types/min-notice), a limit on how far ahead people can book
(https://cal.com/help/event-types/limit-future-bookings) and seats per time slot (`seatsPerTimeSlot`,
https://cal.com/docs/api-reference/v2/event-types/create-an-event-type).

## Decision

1. **An agenda answers *when*; a home visit answers *where and how much*.** An agenda (`agendas`) has a kind, a slot
   duration, a notice in days, an availability window in days, weekly rows (`AgendaHours`: weekday, first slot, last
   slot, places — empty = no limit) and a text quoted to the patient. A home-visit agenda adds `home_visit`: the
   origin address, distance bands and the insurers whose patients pay nothing. dralorenzatti's «Lunes a Sabados de
   7am a 12» is one slot a day 07:00–12:00 with no place limit; a laboratory booking 20-minute visits uses the same
   page. Studies at a fixed hour in a sede can later be another kind.
2. **Notice is in days**, because «con un dia de antemano» means «the day before, at any hour»: notice 1 offers
   slots from tomorrow. It is not a reminder; reminders (Meta-approved templates) are stage 2.
3. **Bookings are code's.** Code computes the free slots (inside notice and window, minus full ones); the bot offers
   only those. A booking (`agenda_bookings`) points to the request, is made in the request's closing (the patient
   confirmed the address and picked one of the free slots), and keeps
   its own copy of the slot and of what was promised (address, km, price), so editing the agenda never changes a
   booking. Capacity is checked under a per-agenda advisory lock (class 107). An agenda ever booked is deactivated,
   never deleted. At most one active home-visit agenda per laboratory (partial unique index).
4. **Addresses are located with Georef**, the Argentine state's address API (https://apis.datos.gob.ar/georef/api:
   free, no key, 200 requests/second shared). Georef ignores a locality written inside the address, so the locality
   is asked apart and resolved to its partido (or to the city for Buenos Aires), and the address is searched inside
   it. An address Georef lacks falls back to the locality's centroid (Mariano: «O a lo sumo en que localidad»).
   Rejected: Google Geocoding + Routes (road km, but a billing account and the patient's address sent to Google); a
   hand-kept table of localities (no lookup, but no address check and spelling variants loaded by hand).
5. **Price by distance bands.** The straight-line km from the origin picks the first band that reaches it
   («hasta 4 km → $5.000»); beyond the last band the laboratory does not go. One rate per km cannot reproduce today's
   prices: measured from Av. Calchaquí 4666, Quilmes is 3–6 km (≈ $1.700/km), Avellaneda 12–15 km (≈ $2.300/km),
   CABA 21–23 km (≈ $2.900/km). Mariano chose bands (2026-10-27). The model never writes an amount.
6. **Exempt insurers are coverage keys** (`name_key`). A rename in the console rewrites them in the same transaction;
   the console flags a key no longer in the coverage list.

## Consequences

- New tables `agendas` and `agenda_bookings`; `/reset` deletes a conversation's bookings before its requests.
- «Configuración → Agendas» and «Reservas» in the console; the conversation books home visits (see
  `docs/architecture.md` «Home visits»). A home visit belongs to its agenda's sede, which LabWin's write needs.
- Not in scope: writing the home visit to LabWin (Mariano: «De lo del alta en labwin del domicilio olvidate.»), road
  distance, holidays, buffers, time zones.

## Amendment 2026-10-28 — insurers that book the visit themselves

The laboratory's WhatsApp history (325 home-visit episodes, March–October 2026) shows that a Método patient is told
«PARA TURNO CON METODO DEBE LLAMAR AL 3754-7777» (143 of 217 Método episodes): Método books and cancels the visit, and
the laboratory sees the day's visits that morning. Booking those patients in our agenda would promise a visit Método
never heard of. Mariano agreed («Si») that for such insurers the bot books nothing and tells the patient how to ask,
with a configured text, while the rest of the request goes on. `HomeVisit.insurer_scheduled` holds `{key, text}`;
renames follow like exempt keys.
