# ADR 0104 — An expired order goes to a person

**Date:** 2026-10-26 · **Status:** accepted (implemented)
**Builds on:** ADR 0012/0018 (pre-write gates), ADR 0067 (coverage in Postgres), ADR 0101 (the gates always block)
**Reverses:** the 2026-10-21 call «Por el momento que el agente no haga nada con respecto al vencimiento»

## Context

Every coverage row has had `order_validity_days` since ADR 0067, and nothing read it. On 2026-10-21 a 200-day-old
order surfaced in a `dralorenzatti` conversation, and Mariano decided the bot would ignore expiry for the time being.
The front desk would handle it.

The biochemist, 2026-10-24: «En dos casos no importa la fecha, Particulares y OSDE. El resto si importa. la validez en
dia de cada obra social lo tenemos creo en lab demo. habria que migrarlo tambien a lorenzatti.» Staging on 2026-10-26:
`labdemo` has days on 85 of its 87 rows (OSDE 90 and PARTICULARES 60 among them, both of which she exempts);
`dralorenzatti` has none. Cober, Activa, Unidad Coronaria, Apres and Medical have no days anywhere. Mariano,
2026-10-26: «asumamos que en algun momento vamos a tener la fecha de vencimientos en dias de las obras sociales que no
estan excentas».

`OrderExtraction.order_date` is vision's reading «tal como figura». A misread date that tells the patient «tu orden
venció» turns a valid order away with a firm wrong answer. That breaks principle 2 (if something does not validate,
hand off) and the rule that the patient never hears an internal gap.

## Decision

1. **A check at the pre-write gates.** `run_gates` compares the order's date with its insurer's
   `order_validity_days` (`gates._check_order_date`). The check uses the laboratory's calendar day in Argentina
   (`order_date.local_date`). An order dated D is valid through D + days. After that it is a critical finding
   (`item: order_date`), and the conversation goes to a person with the usual hand-off text. The patient is never
   told the order expired.
2. **Exempt means no days.** An insurer without `order_validity_days` (OSDE for `dralorenzatti`, or one whose days
   the laboratory has not filled in yet) is never checked. Neither is a particular patient. No new column is added;
   the panel's «Vencimiento de la orden (días)» left blank is the exemption.
3. **Only a date read in full counts** (`app/services/order_date.py`). Day first: `12/10/2026`, `3-9-26`,
   `12 de octubre de 2026`. No year, an impossible day, a future date, or two different dates read nothing, and the
   check is skipped.
4. **The operator sees why.** `validated_data.order_date` keeps what was written, the date read, the days and the
   status (`valid`, `expired`, `unread`, `not_checked`). The dossier's finding reads «Orden vencida — La orden es
   del 26/08/2026 y «MEDIFE» la acepta hasta 60 días.»

The check runs at `complete_request`, where the insurer is settled (the patient may name another one than the order).
It does not run when the order is read.

## Consequences

- `dralorenzatti` checks nothing until its rows get days (the biochemist was asked for them on the validation page,
  `q-re-vigencia-dias`). `labdemo` checks from now on, with OSDE at 90 days until its row is cleared to match her
  answer.
- Whether the days count from the date the doctor writes is still open with the biochemist. The check assumes they do.
- A patient with an expired order answers the remaining questions before the hand-off. Moving the check to the order
  read would save those turns. It would also have to follow an insurer the patient changes. Left for later if the
  desk asks for it.
