# ADR 0048 — Operator console uses shadcn

**Date:** 2026-09-21 · **Status:** accepted  
**Amends:** ADR 0027 (visual kit of `/admin-ui/`)  
**Amended by:** ADR 0066 (theme: lime as accent on warm paper neutrals, no grain)  
**Does not change:** Cookie login, same-origin `/admin/*`, three panes, polling,
take/return, light default, operator copy.

## Context

The operator SPA in `admin-ui/` was hand-styled Tailwind: IBM Plex, paper
palette, native `<select>` / `<dialog>`, one-off chips. That kit did not
compose. We adopted official shadcn (`@shadcn`, style nova, Radix, lucide)
as the component source, then retuned operator colors on top of the preset
tokens.

## Decision

1. **Kit.** shadcn primitives live under `admin-ui/src/components/ui/`. New
   operator UI uses those components instead of one-off markup. The three-pane
   CSS grid stays; no Sidebar/Resizable.
2. **Theme.** Light is still the first-visit default (ADR 0027). Dark mode is
   the `.dark` class on `<html>` (shadcn), not `data-theme`. Fonts come from
   the nova preset (Geist). Brand color is shadcn **lime** from
   [ui.shadcn.com/create](https://ui.shadcn.com/create) (preset `b3QvsRl3Y`:
   nova, radix, theme lime, charts lime). Extra tokens `--human`, `--ok`,
   `--patient` cover queue/thread semantics the preset does not have.
   Failures use `--destructive`.
3. **Overlays.** Order-photo lightbox is shadcn Dialog. Haiku debug is a
   right Sheet. Native `<details>` remains for dense debug folds.
4. **Chat.** The thread is `MessageScroller` → `Message` → `Bubble`. Order
   photos in the hilo are `Attachment`. The SPA is React 19 because
   `@shadcn/react` (MessageScroller) requires it.
5. **Native HTML.** shadcn/Radix is the widget layer. Queue and dossier
   scrolling stay native `overflow-y-auto`. The thread does not: chat.md of
   the official shadcn skill owns that scroll.

## Consequences

- `npx shadcn@latest add` from `admin-ui/` is how new primitives enter the
  tree. Do not hand-copy from GitHub.
- Badge operator tones are variants (`human` / `ok` / `patient`), not raw
  color classes on `className`.
- A Python-only boot without the Vite build still skips the SPA mount if
  `index.html` is missing (ADR 0027).
