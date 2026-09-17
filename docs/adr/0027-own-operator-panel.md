# ADR 0027 — Own the operator panel; Retool dual-run until cutover

**Date:** 2026-09-17 · **Status:** accepted · **Amends:** ADR 0007 (client of
`messages.source`), ADR 0014 (read surface), ADR 0015 (watch patterns + image
build)

## Context

The F1 operator console is a Retool app against `/admin/*`. Increment 1 of the
redesign (wait clock, dossier, signed media JSON) is live. Increment 2 — the
dense three-pane UI — never landed in Retool. Token hygiene, PHI, and the panel
source of truth all live outside this repo. ADR 0015 already burned us once:
Retool was rebuilt against a local API commit staging did not run.

Mariano dropped the visual questionnaire. The SPA is the product front door,
not a Retool clone. Retool stays the operator tool of record until this UI
covers the live F1 workflow (dual-run).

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
`/admin/*` so existing API callers keep working. Per-operator identity remains
the ADR 0007 leftover.

**4. Visual and honesty rules the API already implied.** Light default; dark
toggle remembered in `localStorage` (first visit with no stored choice is
light). Wordmark and titles use IBM Plex Sans, not a display face. Three
panes always: queue · thread · dossier.
Queue client-sorts by `state_changed_at` and splits `DERIVADO_HUMANO` from
`labwin_failed`. Thread has three identities (`direction` + `source`). Media
is `GET /admin/media/{id}` JSON then `<img>`; 404 is “todavía no disponible”.
Dossier omits gates when `validated_data` is null (ADR 0014: omit, don’t stub)
and never invents patient history. 409 from take/return is “no se puede desde
este estado”. Poll list ~5s / open thread ~3s. Browser notification on new
`DERIVADO_HUMANO`.

## Consequences

- Operators dogfood `/admin-ui/` on staging. Login fails closed until
  `ADMIN_API_TOKEN`, `ADMIN_UI_USERNAME`, and `ADMIN_UI_PASSWORD` are set in
  that environment — the form cannot invent credentials.
- A Python-only boot without the Vite build still serves `/health` and
  `/admin/*`; the SPA mount is skipped if `index.html` is missing.
- Bearer `ADMIN_API_TOKEN` remains a valid `/admin/*` credential for scripts
  and leftover clients; the SPA must not send it.
