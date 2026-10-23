# ADR 0097 — Particular prices in the panel, the whole list in the table

**Date:** 2026-10-22 · **Status:** accepted (part 1, viewing, implemented; part 2, import and edit, planned)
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
5. **Part 2, import and edit (planned; open questions with Mariano).** Only an admin may write (ADR 0082).
   - **Import** the laboratory's Excel, with a preview of what it adds, changes and removes. A name keeps the practices
     it already had. A new name is resolved with the bot's matcher (`resolve_nomen` + synonyms), else it stays pending.
   - **Edit** a price, and assign practices with the «Elegí la práctica» search (`search_nomen_rows`).
   - Every write drops the laboratory's `LabwinTables` cache. The CSV and the script stay as the way to bootstrap a
     laboratory.
   - **No history of prices** (Mariano, 2026-10-22): the list is the current one; there is no revisions table and no
     restore, unlike coverage. A change is still logged (`structlog`) with the operator.
   - Still to settle: which column holds the price (the file's «PARTICULAR» column is not the current one).

## Consequences

- Staging needs `scripts.seed_practice_prices` run again after the deploy for the 72 pending rows to appear. Until
  then the table holds the 85 rows it had, and the bot quotes the same studies either way.
- The panel answers «which studies does the bot quote, and at what price» without a terminal. Changing a price still
  takes the CSV until part 2.
- Downgrading the migration deletes the pending rows (the old schema had no place for them).
- Permission tests: `tests/test_practice_prices.py` (an operator reads, an admin may edit, no session and the bearer
  are refused); `tests/test_isolation.py` checks that a laboratory sees only its own list and count.
