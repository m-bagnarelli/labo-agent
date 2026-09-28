# ADR 0067 — Coverage lives in Postgres; spreadsheets are imports

**Date:** 2026-09-26 · **Status:** accepted · **Roadmap:** Configuration panel  
**Reverses:** `docs/architecture.md` «Knowledge bases (Google Drive/Sheets, no DB mirror)» for coverage  
**Does not change:** the coverage columns and their parsing (ADR 0023: `Código Mutual` fallback; blank «acepta foto» = accepts), the matcher (ADR 0049/0051/0063), principle 4 (conditions quoted verbatim), studies (still sheet or local CSV)

## Context

The insurer coverage list was one global Google Sheet read on every cache
miss. The laboratory could not see or correct what the bot answers from
without editing Drive, there was no history of who changed what, and the
source was not per tenant (a blocker before a second laboratory). The
laboratory's admins should see and edit their configuration in the operator
panel, and update it by uploading an Excel/CSV or pointing at a Google Sheet.

## Decision

1. **Postgres is the source of truth for coverage, per tenant.**
   `coverage_entries` holds the current list (unique per tenant on
   `name_key` = `normalize(name)`, what the matcher sees). A spreadsheet is
   only an import; the bot no longer reads it on a turn.
2. **Every change is a revision.** `coverage_revisions` records who
   (`operator_id`, null for scripts), how (`manual | upload | sheet |
   migration | rollback`), a summary (added / changed / removed names) and
   the whole list afterwards (`snapshot`), in the same transaction as the
   change. Restoring is applying a snapshot as a new revision.
3. **The desk reads a tenant-scoped `KnowledgeSource`.** The engine takes a
   factory `knowledge_for(tenant_slug)` (`KnowledgeDirectory.for_tenant`);
   the protocol (`list_coverage`, `get_study`) is unchanged, so the golden
   fixture plugs in as `lambda _: fixture`. Coverage is cached per tenant and
   keyed on the latest revision id: a panel edit is seen on the next turn for
   one small query.
4. **An empty list is unavailable, not a «no».** A tenant with no entries
   raises `KnowledgeUnavailable`; the desk asks or hands off exactly as when
   the sheet was down. A missing row must come from a deliberate edit, never
   from a failed or empty read, because an unmatched insurer is a «no
   trabajamos con…» (ADR 0051).
5. **Transitional bridge.** A tenant with no revision yet reads the coverage
   sheet as before (`COVERAGE_SHEET_ID`). `python -m scripts.import_coverage
   <tenant>` imports it through the same parser (`source=migration`); once a
   tenant has a revision the sheet is no longer read for it. The bridge is
   global (one `COVERAGE_SHEET_ID`): a second tenant seeded before it is
   imported would read LAB DEMO's sheet, so import a new tenant before it
   takes traffic. The bridge is removed when every tenant is migrated —
   staging and production included; removing it first leaves an
   un-imported tenant without coverage (every coverage question derives).
6. **Admins edit, operators read.** `operators.role` (`operator | admin`);
   the env-seeded demo operator is an admin. The panel endpoints (next
   increments) require a tenant-scoped session; the break-glass bearer does
   not edit configuration.

7. **Panel API rules** (`/admin/config/coverage`, `app/admin/config.py`;
   rules in `app/services/coverage_admin.py`):
   - Every write carries the revision the panel showed (`base_revision`);
     writes to one tenant take an advisory lock and a stale revision is a
     409 `revision_conflict`. Two concurrent saves never interleave.
   - No manual edit before the first import (409 `not_imported`): a one-row
     list would silently replace the whole sheet the bot reads.
   - A list is never saved empty (422 `empty_list`).
   - Warnings are reviewed **before** saving: every write accepts
     `dry_run=true`, which runs the same change, rolls it back and returns
     the diff and findings. Findings report only what the change introduces:
     missing or unknown `ObraSoc` code, a name or acronym whose match got
     worse under the bot's own `match_insurer`, a new acronym already used by
     another row, conditions longer than a WhatsApp message.
   - Rows are addressed by `normalize(name)`; a rename updates the row in
     place and is recorded as a change.

8. **Imports are deterministic** (`app/services/coverage_import.py`): an
   `.xlsx` (first tab with a recognizable header; raw request body, no
   multipart dependency), a CSV as Excel saves it (UTF-8 or Windows-1252;
   comma, semicolon or tab) or a Google Sheet link (any tab by `gid`, shared
   with the service account) is parsed by the **same** `parse_coverage_rows`
   the bot's sheet read uses (title rows above the header tolerated, row
   issues reported). No LLM maps columns or touches cells.
   - `replace` makes the file the whole list; `merge` adds and updates and
     removes nothing. A column the file lacks keeps every insurer's current
     value (a file without «Código LabWin» does not wipe the codes).
   - Preview first (`import/preview`, `import/preview-sheet`): parse info,
     row issues, added / changed field by field / removed, findings. Apply
     sends the parsed rows back; the server recombines under the lock (409
     if the list moved).
   - Removing more than max(5, 20 %) of the list at once — by import or by
     restore — needs `confirm_removals` equal to the exact count (409
     `confirm_removals` otherwise).
   - Export (`export.xlsx`) writes headers the parser reads, so a downloaded
     file edited in Excel imports back unchanged.

## Consequences

- The laboratory's list is per tenant; the «per-tenant sheets» blocker is
  gone for coverage (studies remain global until their own increment).
- A bad import no longer fails closed on its own: it answers wrong. The
  import preview, the deletion guard and restore are what protect patients,
  not an outage.
- Studies keep the sheet/CSV path, enabled under the same condition as before
  (Google credentials + `COVERAGE_SHEET_ID`).
