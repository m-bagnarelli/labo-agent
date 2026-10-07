# ADR 0082 — Operator console: configuration behind a gear

**Date:** 2026-10-06 · **Status:** accepted · **Roadmap:** Configuration panel #10  
**Amends:** ADR 0027/0048 (header nav «Conversaciones · Configuración»; config sub-tabs)  
**Does not change:** cookie session, same-origin `/admin/*`, the three-pane inbox, shadcn kit, theme tokens (ADR 0066), admin-only writes (ADR 0067)

## Context

Configuration was a header tab next to «Conversaciones», with «Obras sociales · Prácticas» as ghost sub-tabs above
the page and «Nombres recordados» stacked as a card under the practice form. Mariano found the console «de juguete»:
the operator's daily surface is the inbox, and configuration competed with it at the same level. The redesign was
agreed on a Claude Design canvas («Consola — Configuración») before any code; this ADR is its first increment
(navigation). Theme and page layout follow in later increments under the same canvas.

## Decision

1. **The header carries no section tabs.** Left: the laboratory's name (links to the inbox). Right: theme toggle,
   a gear icon link to configuration (tooltip «Configuración», `aria-current` while in it), «Salir». No tenant menu:
   a session sees one laboratory (ADR 0028), so there is nothing to switch.
2. **Configuration has its own section nav** (`SettingsLayout`): «← Conversaciones», then under «Laboratorio» one link
   per page — Obras sociales, Prácticas, Nombres recordados. A column beside the page on wide screens, a scrolling row
   on top on narrow ones. Plain links styled as ghost buttons, not shadcn Sidebar (ADR 0048 keeps Sidebar out).
3. **«Nombres recordados» is its own page** (`#/config/nombres`), no longer stacked under Prácticas.
4. **Routes:** `#/config` (Obras sociales, unchanged so bookmarks keep working), `#/config/practicas`,
   `#/config/nombres`.

## Consequences

- New configuration pages add one entry to `SECTIONS` in `admin-ui/src/components/SettingsLayout.tsx`.
- Later increments on the same canvas: neutral primary and smaller radii (amends ADR 0066 point 1), page header +
  dialogs + row menus for Prácticas and Nombres recordados, then Obras sociales.
