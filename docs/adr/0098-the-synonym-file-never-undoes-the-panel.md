# ADR 0098 — The synonym file never undoes the panel

**Date:** 2026-10-23 · **Status:** accepted
**Amends:** ADR 0079 amendment (2026-10-21: «Rows upsert by key and the script never deletes») · **Does not change:** that
synonyms are global, how the matcher reads them (ADR 0079, 0091), who may write them (ADR 0082)

## Context

Study synonyms reach the database two ways:
- **The file.** `data/practice_aliases_labdemo.csv` is loaded by `scripts.seed_practice_aliases`. The file is our
  curated work, reviewed in PRs. The biochemist's answers enter through it in bulk (281 still pending), and it carries
  the synonyms to every laboratory and environment.
- **The panel.** An admin adds, edits or removes one in «Configuración → Sinónimos». An operator remembers one with
  «Guardar como sinónimo» in the dossier.

The script upserted by key and never deleted. After a panel edit, a reload put the file's practices back. After a panel
removal, a reload brought the synonym back. Neither said anything. The same flaw in the price list was fixed by ADR
0097's amendment, where the file now loads only the first list. That does not fit synonyms, because the file is how
validated batches keep arriving. Mariano: what a person did in the panel must never be undone by a reload.

On 2026-10-23 staging held exactly the file in both laboratories (1380 keys each, no differences), so nothing had been
lost yet.

Established tools handle seed data the same way. In Odoo, records declared in a module's data files with
`noupdate="1"` are «only loaded when installing the module». A later update of the module does not reapply them, so
what a user changed survives
([Odoo 18, data files](https://www.odoo.com/documentation/18.0/developer/reference/backend/data.html)).

## Decision

1. **Every synonym knows who last wrote it.**
   - `practice_aliases.origin` is `file` (the script) or `panel` (a person, from «Configuración» or the dossier).
   - The migration (`c3d8a5e7f914`) marks rows with an `operator_id` as `panel` and the rest as `file`.
2. **A removal from the panel leaves a mark.**
   - «Quitar» sets `deleted_at` (and `origin = panel`) in every laboratory instead of deleting the row.
   - The matcher, the panel's list and count, and «Quitar» itself skip marked rows.
   - Remembering the study again, from the panel or the dossier, clears the mark everywhere.
3. **The script never touches what a person did.** It still checks everything before writing anything. Then, per
   laboratory and per key:
   - it inserts a key the database lacks;
   - it updates a `file` row whose practices or condition differ;
   - it leaves alone a `panel` row that differs, and a removed one. It lists each, as ««TSH»: el panel dice T4L; el
     archivo dice TSH» or ««PSA»: quitado en el panel; el archivo dice PSA», so the file can be brought in line.
   - It still never deletes. The dry run prints the same report.
4. **The file stays the way validated batches arrive.** The biochemist's answers keep going into the CSV through a PR
   and a load, and they update every synonym nobody changed by hand. A synonym a person changed is corrected in the
   panel.

## Consequences

- A reload is safe at any time: it can add and correct the file's own rows, never a person's.
- The file can lag behind the panel. The script's report shows where, and bringing the file in line is a normal PR. A
  new environment loaded from a file that lags gets the file's version of those synonyms.
- Removed synonyms stay as rows. They do not count, match or list, and downgrading the migration deletes them.
- Checked by hand on a scratch database with the real file, in two laboratories:
  - before any panel change, a load found 1380 unchanged;
  - an edit (TSH → T4L) and a removal (PSA) were made the way the panel makes them;
  - a reload then reported both, «2 left as the panel has them», and both stayed.

  The migration went down and up, and `alembic check` was clean.
- Tests (`tests/test_practice_aliases.py`):
  - «Quitar» marks the synonym removed in every laboratory;
  - adding it again brings it back everywhere.
