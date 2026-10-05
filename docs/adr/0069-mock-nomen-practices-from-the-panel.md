# ADR 0069 — Staging practices for the mock LabWin are added from the panel

**Date:** 2026-10-05 · **Status:** accepted · **Roadmap:** Configuration panel #9  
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

1. **Added practices live in the app's Postgres, per tenant**
   (`mock_nomen_rows`, unique per tenant on `normalize(nombre)`). The mock is
   never written. A name equal to an existing Nomen name, or with the same
   `spelling_key` (ADR 0068), is refused with 409: two rows under one key
   would make every misspelling of it ambiguous and derive.
2. **`LabwinTables` appends them to the Nomen it reads**, before building
   `GateTables`, so tools, gates and the spelling/typo matcher see them like
   any mock row. Writes drop the tenant's cached tables, so the bot picks a
   practice up on the next turn (one uvicorn process).
3. **Staging only, enforced on the server, failing closed.** The merge is
   wired only when `ENVIRONMENT != production`, and applies only while the
   tenant's LabWin answers `GET /health` with `backend: "mock"` (checked on
   every table refresh; any error = real LabWin). The panel routes
   (`/admin/config/mock-nomen`) answer 404 otherwise, and the panel shows the
   «Prácticas (prueba)» tab only when the list loads.
4. **Panel:** «Configuración → Prácticas (prueba)» lists the mock's Nomen
   (searchable) and the added rows; an admin adds Nombre + Abrev (+ Código,
   Precio) — «Copiar» on a mock row prefills everything but the name, for
   aliases — and deletes added rows. Operators read. No revisions: a row is
   the whole change, and deleting it is the undo.

## Consequences

- No more PRs to unstick a staging order on a missing practice.
- A practice with a **new** Abrev is known to the bot but not to the mock's
  catalog: the mock's protocol shows that line with blank Nombre/Codigo/Precio.
  Nothing in the app reads them back. Aliases (existing Abrev) are unaffected.
- This is not the per-tenant synonym feature for a real LabWin (roadmap
  «Practice synonyms»): that one must never pretend a row exists in LabWin
  and needs its own design.
