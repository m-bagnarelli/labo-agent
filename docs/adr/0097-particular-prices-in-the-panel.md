# ADR 0097 — Particular prices in the panel, the whole list in the table

**Date:** 2026-10-22 · **Status:** accepted (part 1, viewing, and part 2, editing, implemented); amended 2026-10-23
(the CSV loads only a laboratory's first list)
**Amends:** ADR 0096 (studies still to map were left out of `practice_prices`; «no panel editor yet») · **Does not
change:** how the bot looks a price up and quotes it (ADR 0096 §3–5), the matcher (ADR 0079)

## Context

ADR 0096 loaded `dralorenzatti`'s particular price list from a CSV with a script. The panel showed nothing of it beyond
the «Precio particular de …» line in a conversation's «Consultó». The laboratory cannot see which studies the bot quotes,
at what price, from which list, and which ones wait for the biochemist; changing a price takes a commit, a deploy and a
terminal.

Where the prices go in the panel was settled with Mariano (2026-10-22): a section of its own under «Configuración», not a
column in «Prácticas». The list is not shaped like the catalog. The catalog has 1551 practices and only 85 have a price.
One price can cover several practices (UROCULTIVO = RDC + TIP + ATB). A study still to map has no practice to sit on.
The bot cites the list's own name for the study, not Nomen's. And the list is a dated document the laboratory replaces
whole. Established tools keep price lists apart from the product catalog in the same way:
- Odoo's pricelists have their own menu (Sales → Products → Pricelists), with a validity period per list
  ([Odoo 18 docs](https://www.odoo.com/documentation/18.0/applications/sales/sales/products_prices/prices/pricing.html)).
- Shopify's B2B catalogs set «the products and pricing your B2B customers can access», including a subset of products
  ([Shopify Help](https://help.shopify.com/en/manual/b2b/catalogs/overview)).

## Decision

1. **The table holds the whole list.** `practice_prices` keeps every study on the laboratory's list.
   - A study whose practices are not confirmed is a row with empty `abbreviations` and a null `practices_key`. The panel
     shows it as «Falta confirmar».
   - `name_key` (the normalized study name, unique per laboratory) is a row's identity from one list to the next.
   - `practices_key` stays unique per laboratory among the rows that have one (a partial unique index). So a set of
     practices still has one price, and PTH / PARATHORMONA, two prices for one practice, both stay pending until the
     laboratory picks one.
   - Migration `b7e4f1a9c352` backfills `name_key` for the rows already loaded.
2. **The bot is unchanged.** `PracticePriceRepository.by_slug`, what `lookup_price` reads through the tables cache,
   returns only rows with practices.
3. **The loader takes the pending rows too.** `scripts.seed_practice_prices` writes them instead of leaving them out.
   A file is refused, with nothing written, when any of these holds:
   - two rows normalize to the same study;
   - two rows have the same practices, even at the same price. Before, a second row with the same set and price was
     silently dropped; now that every name is a row, a dropped name would vanish from the panel.

   `data/practice_prices_dralorenzatti.csv` loads 157 studies: 85 with practices, 72 pending.
4. **Part 1, viewing.** Every operator of the laboratory can see the list.
   - `GET /admin/config/prices` returns the list's date and file, `can_edit`, and every row: the study as written, its
     practices named from the catalog, the amount and `priced` | `pending`.
   - «Configuración → Precios» has a search (study, abbreviation, practice name), a filter (Todos / Con práctica / Falta
     confirmar) and the list's date and file. The nav count is every study on the list.
   - The side sheet of a practice in «Prácticas» shows its price only when the list prices that practice alone: that is
     exactly what the bot would quote. A practice that is part of a multi-practice price says «Parte de UROCULTIVO
     ($20.000)»: RDC alone has no price. Both link to the list, searching for the abbreviation.
   - The break-glass bearer gets 403, like the rest of «Configuración» (ADR 0028).
5. **Part 2, edit.** Only an admin may write (ADR 0082).
   - `PUT /admin/config/prices/{key}` sets a study's price and practices; no practices puts it back in «Falta
     confirmar». The «⋯» menu of a row opens the dialog: the price (whole pesos, «El bot dice $17.500.») and the
     practices, picked with the same search as «Elegí la práctica» (`search_nomen_rows`) over
     `GET /admin/config/prices/practices`.
   - Practices are checked against the laboratory's practice catalog (`practice_catalog`), as the loader does, not
     against LabWin's Nomen: the catalog is in Postgres, so editing works for a laboratory without LabWin's API
     (`dralorenzatti` in production). An abbreviation the catalog lacks: 409 `unknown_practice`.
   - One set of practices, one price: practices another study already has get 409 `practices_taken` with that study's
     name, and the panel says «Esas prácticas ya tienen precio en «PTH».».
   - Studies are neither added nor removed in the panel.
   - **No file upload in the panel** (Mariano, 2026-10-22). A new list from the laboratory is typed in the panel, price
     by price (amendment below).
   - **No history of prices** (Mariano, 2026-10-22): the list is the current one; there is no revisions table and no
     restore, unlike coverage. A change is still logged (`structlog`) with the operator.
   - Every write drops the laboratory's `LabwinTables` cache.

## Consequences

- Staging needs `scripts.seed_practice_prices` run again after the deploy for the 72 pending rows to appear. Until
  then the table holds the 85 rows it had, and the bot quotes the same studies either way.
- The panel answers «which studies does the bot quote, and at what price» without a terminal, and an admin changes a
  price or confirms a study's practices there; the bot quotes it at once.
- Downgrading the migration deletes the pending rows (the old schema had no place for them).
- Permission tests: `tests/test_practice_prices.py` (an operator reads and cannot edit, an admin may, no session and
  the bearer are refused); `tests/test_isolation.py` checks that a laboratory sees only its own list and count and that
  another laboratory's admin gets 404 editing a price, with nothing changed.

## Amendment (2026-10-23): the CSV loads only the first list

As shipped, `scripts.seed_practice_prices` deleted a laboratory's list and wrote the CSV again. Run after an admin had
edited in the panel — «por las dudas», to apply a corrected synonym as ADR 0096 §2 said, or with a new list from the
laboratory — it silently undid those edits: a study confirmed in the panel went back to «Falta confirmar», a corrected
price to the old one. Mariano: that must never happen. The laboratory's list changes little.

- **The database is the source of truth**; an admin keeps it in «Configuración → Precios»: prices, practices, and a new
  list from the laboratory, price by price.
- **The CSV is only the first load.** The script loads a laboratory that has no list yet (production, a new laboratory,
  a laptop) and refuses one that has, with nothing written, dry run included: «dralorenzatti already has its list
  (2026-03-07, 157 studies), nothing written: changes are made in «Configuración → Precios»». There is no override.
  The repository method no longer deletes (`add_list` instead of `replace_all`).
- `data/practice_prices_dralorenzatti.csv` stays as the record of the March 2026 list and the first load of
  production. It is not updated with the panel's edits.
- Checked by hand on a scratch database: a first load and its dry run work; with a row edited afterwards (PTH,
  $99.999), the dry run, a reload of the same list and a load with a later `--valid-from` are refused and the edit
  stays; another laboratory with no list still loads.
