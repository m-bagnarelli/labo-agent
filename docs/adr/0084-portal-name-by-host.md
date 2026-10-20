# ADR 0084 — The panel names its laboratory by host

**Date:** 2026-10-07 · **Status:** accepted  
**Amends:** ADR 0027 (login screen), ADR 0028 (header shows the tenant's name)  
**Does not change:** one login for every tenant, cookie session scoped to the operator's tenant, `tenants` table

## Context

The login said «Labo · Consola» with a flask icon and a marketing preview of the console. Mariano wanted it to feel like
a laboratory's portal and to read «LabDemo». Before anyone logs in the panel does not know which laboratory it serves:
there is one login for all tenants, and the session decides the tenant only afterwards. The name had to be per tenant,
not written into the SPA.

## Decision

1. **Per-tenant config, no migration.** Each tenant in `tenants*.json` may set `portal_name` (the panel's name for the
   lab; the title-cased `name` when empty — «LAB DEMO» → «Lab Demo») and `portal_hosts` (hostnames the panel is
   served on for that lab). The app keeps the loaded config on `app.state.tenants`.
2. **Public `GET /admin/portal` → `{name}`.** It resolves the lab by `X-Forwarded-Host`/`Host` against
   `portal_hosts`; with no match and exactly one tenant configured it answers that tenant, otherwise `null`. Only the
   name leaves the server.
3. **The login is a portal page (canvas «Consola — Login», option A):** «{name} | Portal del laboratorio» on top, a card
   «Ingresar al portal» with Usuario / Contraseña («Mostrar») and «Ingresar», the access help under it and «Acceso
   exclusivo para el personal autorizado.» at the foot. No icon, no preview. With no name, only «Portal del
   laboratorio».
4. **The header uses the same name** (`/admin/session` → `tenant_display_name` from `portal_name`).

## Consequences

- A second laboratory needs its own host in `portal_hosts` (and its domain on Railway) before its login shows its
  name; until then a multi-tenant deployment shows none.
- Restricting a host's login to that lab's operators is a later step on the same resolution.
- `LoginPreview.tsx` is gone.

## Amendment (2026-10-20): the laboratory's logo

A tenant may set `portal_logo`, a relative path to an image the panel bundle ships under `admin-ui/public/` (e.g.
`logos/dralorenzatti.png`, served at `/admin-ui/logos/…`). The config validates it as a relative image path — no
scheme, no leading `/`, no `..` — so it can never point outside the bundle. `GET /admin/portal` answers `{name, logo}`
and `/admin/session` adds `tenant_logo`; the login and the header show it round (shadcn `Avatar`, white fill so it
reads in dark mode) to the left of the name. Without one, the name stands alone (no initials). A logo is changed by a
PR, like `portal_name`; uploading it from the panel was left out (it would need storage and an upload endpoint).
`dralorenzatti` has one (cleaned from a WhatsApp photo: squared back to a circle, background made transparent);
`labdemo` has none.
