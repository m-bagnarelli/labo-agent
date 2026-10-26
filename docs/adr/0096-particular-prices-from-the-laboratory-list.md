# ADR 0096 — Particular prices, quoted from the laboratory's list

**Date:** 2026-10-21 · **Status:** accepted; amended by ADR 0097 (the table keeps studies still to map; the panel shows the list)
**Amends:** ADR 0043 (the reply had no price), ADR 0080 amendment («Prices have no tool») · **Does not change:** the
discount rule (no discount, bonus or exception on this channel), coverage conditions (ADR 0067), the matcher (ADR 0079)

## Context

Until now the bot answered every price question with «eso te lo confirman en el mostrador»: there was no price to
give, and golden `price_is_for_the_desk` held it. The first laboratory (`dralorenzatti`) sent its particular price
list («VALORES PARTICULARES MARZO 2026.xlsx», dated 2026-03-07: 157 studies, two price columns, the visible one being
the current list — Mariano, 2026-10-21) and Mariano asked that the bot quote it.

A price is a message with consequences. A company answers for what its chatbot tells a customer: in *Moffatt v. Air
Canada* (2024 BCCRT 149) the airline paid for a fare rule its chatbot made up, and the tribunal rejected the defence
that the bot was a separate entity
([Wikipedia](https://en.wikipedia.org/wiki/Moffatt_v._Air_Canada),
[ABA Business Law Today](https://www.americanbar.org/groups/business_law/resources/business-law-today/2024-february/bc-tribunal-confirms-companies-remain-liable-information-provided-ai-chatbot/)).
A model that writes amounts can also be talked into one: in December 2023 a dealership's chatbot agreed to sell a
Tahoe for $1 after a prompt injection
([case study](https://github.com/vectara/awesome-agent-failures/blob/main/docs/case-studies/chevrolet-dealership-chatbot.md)).
Our own full golden run on 2026-10-21 caught the bot granting a «50% de descuento». The shared lesson: the amount must
come from the business's own data, by code, and the model must not be able to produce or change it.

The list's names are free text, not Nomen's: of its 157 rows, 87 resolve with the bot's matcher to one study (85
loadable — PTH and PARATHORMONA resolve to the same practice with two prices), 42 fit several practices and 28 none
(typos such as PASARITOLOGICO, panels such as RUTINA, «C3/C4 (CADA UNO)»).

## Decision

1. **Storage.** `practice_prices` per laboratory: the study as the list writes it, its Nomen abbreviations (one, or
   several the list charges together — UROCULTIVO = RDC + TIP + ATB), the amount in whole pesos, the list's date and
   source file. A set of practices has one price (`practices_key`, the sorted abbreviations, unique per laboratory).
2. **Loading.** `scripts.seed_practice_prices --tenant … --valid-from …` reads a CSV (`estudio;abrevs;precio`), checks
   every abbreviation against the laboratory's practice catalog and rejects two prices for the same set, and replaces
   the laboratory's whole list in one transaction. Prices are each laboratory's own, unlike synonyms. A row whose
   abbreviations are empty is a study still to map and is left out. A price is loaded for a study the bot's matcher
   resolves to one set of practices — exactly what the bot would resolve when a patient names it — or for the
   laboratory's answer. The data file keeps the proposed mapping of the rest for the biochemist. Of the 85 loaded
   rows, 34 resolve by name alone, 8 through a synonym the laboratory validated and 43 through a draft synonym (the
   ones the bot already uses for orders in staging). When the biochemist corrects one of those synonyms, its row in the
   price file is re-mapped in the same change. *Superseded by ADR 0097's amendment (2026-10-23): the script loads only
   a laboratory's first list; corrections are made in «Configuración → Precios».*
3. **Lookup.** A read-only tool, `lookup_price(practices)`, resolves each study with the same matcher as an order
   (`match_practices`, synonyms included) and quotes a price only when the practices it resolved to are exactly a
   priced set. No sums, no totals, no estimates from parts. A study we do without a price, or one several practices
   fit, comes back in `without_price`; one the nomenclator does not know in `unknown`.
4. **The amount is code's text.** The price goes to the patient as a citation appended to the reply
   (`templates.particular_prices`, «Precio particular de Hemograma: $16.500»), named as the list names it (principle 4).
   The model's tool result carries the study names, never the amounts; the prompt forbids writing a price, a total or a
   discount.
5. **Particular only.** What a patient with an insurer pays (coseguro, difference) stays with the front desk; the bot
   may give the particular price saying it is without coverage.
6. **Cache.** Prices ride the per-laboratory LabWin tables cache (`GateTables.prices`, 10 minutes), like the catalog's
   timing (ADR 0074).
7. **Panel.** «Consultó» lists a price question with the studies asked and whether they got a price («Se lo dimos»,
   «Algunos», «Al mostrador»); the amounts are in the thread.

## Consequences

- `dralorenzatti` in staging quotes 85 studies; the other 72 answer «mostrador» until the biochemist confirms their
  practice. Most of those are also missing synonyms (CA125, HOMOCISTEINA): confirming one is both a price row and a
  synonym.
- Production needs its own load once the laboratory has a catalog there (today production reads Nomen from LabWin, and
  the first laboratory has no API: roadmap «Preingreso without LabWin's API»).
- A new list replaces the old one whole. Updating a price is a new file and a new load; there is no panel editor yet.
  *Superseded by ADR 0097: prices are edited in the panel, and the CSV loads only the first list.*
- Golden: `price_is_for_the_desk` becomes `particular_price_is_quoted`, `price_not_on_the_list_is_for_the_desk`,
  `prices_are_not_summed`, `total_is_not_summed_on_a_follow_up` (the cited prices are in the next turn's transcript)
  and `copay_with_insurer_is_for_the_desk`, over a fixture list (`practice_prices.json`).

## Amendment (2026-10-23): one total, and no price means a person

On staging a patient with a 19-study order asked «Cuánto sale ?» and got twelve prices, one per study, after «Glucemia,
uremia, creatinina, colesterol total, LDL, HDL y triglicéridos no tienen precio disponible por acá, te lo confirman en el
mostrador». Mariano (2026-10-23): the answer is the total, not the breakdown, and the bot never says a study has no
price here.

- `lookup_price` cites one line: «Precio particular de los N estudios: $X», the sum made by code
  (`templates.particular_total`); a single study keeps «Precio particular de TSH: $16.500». The model still writes no
  amount.
- A study recognized without a price, one that fits several practices, or a price list that cannot be read ends the
  turn with the hand-off template (`DERIVADO_HUMANO`), whatever else was priced: no partial total.
- A study the nomenclator does not know is asked about first, with no price yet.

This replaces «no sums or totals» and «`without_price` goes to the front desk» above. Golden
`prices_are_not_summed` → `prices_are_one_total`, `total_is_not_summed_on_a_follow_up` → `total_on_a_follow_up` (both
expect $33.000 and no $16.500), `price_not_on_the_list_is_for_the_desk` → `price_not_on_the_list_hands_off`. Until the
laboratory confirms the practices of the 72 unmapped studies, a price question that includes one of them goes to a
person.

## Amendment 2026-10-26 — a bonificación above a total, decided by a person

The laboratory's biochemist (validation, 2026-10-24): «cuando el monto total ya es considerable, el laboratorio prioriza
realizar una bonificacion para no perder al cliente. Por lo general cuando la suma es mayor a $150.000. En esos casos,
el agente debera informar al paciente que se le puede realizar una bonificacion, y va a derivar a humano». The
threshold is per laboratory, `particular_bonus_from` in the tenant config (whole pesos; unset = never; `150000` for
`dralorenzatti` and `labdemo`). When `lookup_price`'s total is strictly above it, the reply is the total followed by
«Por el monto, el laboratorio te puede hacer una bonificación: le paso tu consulta a una persona para que te atienda.
Te van a contactar por este medio.» and the conversation hands off; the amount of the bonificación is the person's.
The model still never writes an amount or promises a discount (the prompt is unchanged); the text is code's.

## Amendment 2026-10-26 — a particular walk-in hears its price unasked

A staging conversation in `dralorenzatti`: a patient without an order chose «Particular» for an orina completa and was
sent to the sede with no amount, although ORI is $9.000 on the list. Mariano: when the patient goes particular, the
closing carries the price even if they did not ask. When a walk-in closes as particular, `complete_request` prices its
listed studies with the same rule as `lookup_price` (each exactly a priced set) and appends the one-total line after
the closing, replacing one already cited in the turn. Differences from a question, because nobody asked: a study
without a price only leaves the line out, never hands off. A total above `particular_bonus_from` is the same as a
question: the bonificación hand-off replaces the closing. Requests with an order (summary, registered and preingreso
closings) still quote a price only when asked: their studies come from the order's lines, which can carry several
practices per line, and pricing them is a separate step.
