# ADR 0069 — The mock LabWin's nomenclator is edited from the panel (staging)

**Date:** 2026-10-05 · **Status:** superseded by ADR 0071 (the practice catalog) · **Roadmap:** Configuration panel #9  
**Builds on:** ADR 0021 (`mock_labwin` is staging's LabWin), ADR 0067 (configuration in Postgres, admin-only writes)  
**Does not change:** the gates and matchers (ADR 0037/0068), what is sent to LabWin, production

## Context

Staging's LabWin is `mock_labwin`, whose `Nomen` is `mock_labwin/data.json`
loaded in memory. Every practice a staging order named that the mock lacked
derived to a human and needed a PR to add one row (#53, #54, #60, #61, #78),
most of them aliases: an existing Abrev/Codigo under another name. The
laboratory's admin should be able to add them from the panel.

The mock keeps no state across restarts. Writing to the mock at runtime
would vanish on its next deploy unless it got a volume (infra change).

## Decision

1. **Changes live in the app's Postgres, per tenant** (`mock_nomen_rows`);
   the mock is never written. A row either adds a practice the mock does not
   have (`replaces` null), or corrects one of the mock's rows, keyed by
   normalized `Abrev|Nombre` (`replaces`): its values replace that row in
   place, or `hidden` removes it. Mock rows nobody touched keep following
   `data.json`. A name the bot would read as an existing one (equal once
   normalized, or the same `spelling_key`, ADR 0068) is refused with 409:
   two rows under one key make every misspelling of it ambiguous and derive.
   An update that keeps the row's name is not checked (the mock already has
   two rows sharing a name).
2. **`LabwinTables` applies them to the Nomen it reads**
   (`effective_nomen`), before building `GateTables`, so tools, gates and the
   spelling/typo matcher see the edited list. The panel lists through the
   same function. Writes drop the tenant's cached tables, so the bot sees a
   change on the next turn (one uvicorn process).
3. **Staging only, enforced on the server, failing closed.** The merge is
   wired only when `ENVIRONMENT != production`, and applies only while the
   tenant's LabWin answers `GET /health` with `backend: "mock"` (checked on
   every table refresh; any error = real LabWin). The panel routes
   (`/admin/config/mock-nomen`) answer 404 otherwise, and the panel shows the
   «Prácticas» tab only when the list loads.
4. **Panel:** «Configuración → Prácticas» is one searchable list, the Nomen
   the bot reads. An admin adds a practice (Nombre and Abreviatura required,
   Código and Precio optional) and can update or delete any row, with a
   confirmation before deleting. Operators read. No revisions or restore: a
   hidden mock row comes back only by adding it again.

## Consequences

- No more PRs to unstick a staging order on a missing or wrong practice.
- A practice with a **new** Abrev is known to the bot but not to the mock's
  catalog: the mock's protocol shows that line with blank Nombre/Codigo/Precio.
  Nothing in the app reads them back. Aliases (existing Abrev) are unaffected.
- This is not the per-tenant synonym feature for a real LabWin (roadmap
  «Practice synonyms»): that one must never pretend a row exists in LabWin
  and needs its own design.
