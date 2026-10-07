# ADR 0083 — Operator console: neutral primary, lime as the brand accent

**Date:** 2026-10-06 · **Status:** accepted · **Roadmap:** Configuration panel #10  
**Amends:** ADR 0066 point 1 (lime as `--primary`), ADR 0048 point 2 (radius of the nova preset)  
**Does not change:** warm paper neutrals and two surfaces (ADR 0066 points 2–3), Geist / Geist Mono, `.dark` class,
`--human` / `--ok` / `--patient` / `--destructive`, light default

## Context

Second increment of the console redesign agreed on the Claude Design canvas «Consola — Configuración» (ADR 0082).
Every primary button — «Tomar el hilo», «Enviar», «Finalizar», «Entrar», «Agregar» — was solid lime with dark green
text, and every checked checkbox was lime too. With 10 px buttons and 14 px cards, that was most of what made the
console read «de juguete».

## Decision

1. **`--primary` is ink.** Light: `oklch(0.205 0.008 85)` with `oklch(0.985 0.003 90)` text; dark: the inverse
   (`oklch(0.955 0.006 90)` with `oklch(0.17 0.008 85)`). Default buttons, default badges, checked checkboxes and radios,
   `accent-color` and `link` buttons follow it.
2. **Lime becomes `--brand`** (`--brand-foreground`), the same shadcn lime values `--primary` had. It is used for:
   the focus ring (`--ring`, unchanged), the operator's bubble (`Bubble` `tinted` now derives its tint from `--brand`
   instead of `--primary`), the login mark and the login preview's glow. Nothing else.
3. **Smaller radius:** `--radius` 0.625rem → 0.4rem. Buttons and inputs ~6 px, cards and dialogs ~9 px.

Contrast (WCAG): primary text on primary 18.8 light / 15.5 dark; the primary against the page 16.5 / 15.6; text on
the operator bubble 14.4 / 17.1; focus ring against a card 5.0.

## Consequences

- `ui/bubble.tsx` diverges from the stock shadcn file in the `tinted` variant (`--brand` instead of `--primary`); a
  `shadcn add` that overwrites it must keep that.
- New UI that wants the brand color uses `bg-brand` / `text-brand-foreground`, never `primary`.
