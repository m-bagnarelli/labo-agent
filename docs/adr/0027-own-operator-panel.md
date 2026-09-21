# ADR 0027 — Own the operator panel

**Date:** 2026-09-17 · **Status:** accepted · **Amended:** 2026-09-17
(cutover: hosted F1 console retired) · **Login superseded:** see
[ADR 0028](0028-operators-per-tenant.md) · **Visual kit superseded:** see
[ADR 0048](0048-operator-console-shadcn.md) (shadcn nova; `.dark` class;
Geist) · **Amends:** ADR 0007 (client of
`messages.source`), ADR 0014 (read surface), ADR 0015 (watch patterns + image
build)

## Context

The F1 operator console lived outside this repo, so token hygiene, PHI, and
the panel source of truth could drift from what staging actually ran
(ADR 0015). Increment 1 of the redesign (wait clock, dossier, signed media
JSON) is live on `/admin/*`. Increment 2 — the dense three-pane UI — ships
here as a same-origin SPA.

Mariano dropped the visual questionnaire. The SPA is the product front door.
Cutover is done: operators use `/admin-ui/` only.

## Decision

**1. New client, same `/admin/*`.** Vite + React + TypeScript + Tailwind in
`admin-ui/`. The WhatsApp agent, FSM, LabWin, outbox, and the admin router
shapes stay. Take/return/write still go through `handoff.py`.

**2. Same-origin static files from the existing FastAPI process.** Built
assets mount at `/admin-ui/`. No CORS, no second Railway service, no new
Python dependencies (`StaticFiles` is already in Starlette). Railpack installs
Node 22 and runs `cd admin-ui && npm ci && npm run build` after the detected
Python build (`railpack.json`). `railway.json` watch patterns include
`admin-ui/**`.

**3. Auth is username + password for the SPA; bearer stays for the API.**
One demo operator for LAB DEMO. Credentials are `ADMIN_UI_USERNAME` and
`ADMIN_UI_PASSWORD` in env (fail-closed if either is empty). `POST /admin/login`
sets an httpOnly `labo_admin_session` cookie (HMAC-SHA256, signed with
`ADMIN_API_TOKEN`, password fingerprint mixed into the MAC so a password
rotation drops outstanding sessions). `POST /admin/logout` clears it. The
browser never holds `ADMIN_API_TOKEN`; the JS bundle never contains
credentials. `Authorization: Bearer ADMIN_API_TOKEN` remains accepted on
`/admin/*` for scripts. Per-operator identity remains the ADR 0007 leftover.

**Amendment 2026-09-17 (ADR 0028).** Login is the `operators` table, not the
env pair. Env only seeds the demo row. Cookie sessions are scoped to one
tenant; the bearer is unchanged (superuser).

**4. Visual and honesty rules the API already implied.** Light default; dark
toggle remembered in `localStorage` (first visit with no stored choice is
light). Wordmark and titles follow the shadcn nova preset (ADR 0048), not a
display face. Three panes always: queue · thread · dossier.
Queue client-sorts by `state_changed_at` and splits `DERIVADO_HUMANO` from
`labwin_failed`. Thread has three identities (`direction` + `source`). The SPA
composer (textarea + Enviar) is disabled until the conversation is
`CONTROLADO_POR_HUMANO`; `POST /admin/conversations/{id}/messages` still
accepts a human message without takeover. Media
is `GET /admin/media/{id}` JSON then `<img>`; 404 is “todavía no disponible”.
Dossier omits gates when `validated_data` is null (ADR 0014: omit, don’t stub)
and never invents patient history. 409 from take/return is “no se puede desde
este estado”. Poll list ~5s / open thread ~3s. Browser notification on new
`DERIVADO_HUMANO`.

## Consequences

- Operators use `/admin-ui/` on staging. Cookie login fails closed until
  `ADMIN_API_TOKEN` is set **and** at least one `operators` row exists
  (ADR 0028). `ADMIN_UI_*` only seed the LAB DEMO operator on
  `seed_tenants`; they are not the login check. The form cannot invent
  credentials.
- A Python-only boot without the Vite build still serves `/health` and
  `/admin/*`; the SPA mount is skipped if `index.html` is missing.
- Bearer `ADMIN_API_TOKEN` remains a valid `/admin/*` credential for scripts
  and sees every tenant; the SPA must not send it.
