# ADR 0066 — Operator console theme: lime as accent on warm neutrals

**Date:** 2026-09-23 · **Status:** accepted  
**Amends:** ADR 0048 (theme, point 2)  
**Does not change:** shadcn nova kit, three-pane grid, light default (ADR 0027),
`.dark` class, operator tokens `--human` / `--ok` / `--patient`.

## Context

ADR 0048 took shadcn lime (preset `b3QvsRl3Y`) and #50 put the pre-shadcn
paper background and a grain overlay back on top of it. The two did not
match: the page was warm beige, but `--muted`, `--accent`, `--border` and
`--input` stayed pure neutral grey from the preset. Measured contrast
(WCAG, light theme):

- Lime as text (the «Tomadas» queue heading, `text-primary`) on the page: 1.36.
- The selected queue row (`bg-muted`) against the page: 1.04 — invisible.
- `--border` against the page: 1.12.
- `--muted-foreground` on the page: 4.19 (below AA).

Every pane shared one background, so the working surface did not stand out.
`font-mono` had no face loaded and fell back to the system mono. The
operator bubble was solid lime, the loudest thing on screen.

## Decision

1. **Lime is an accent, not a surface.** `--primary` keeps shadcn lime for
   primary buttons, focus ring and `accent-color`. Lime is never text on the
   page. The operator bubble uses the stock Bubble `tinted` variant (a light
   lime tint with foreground text) instead of `default`.
2. **Warm paper neutrals, no grain.** Every neutral token (`--background`,
   `--muted`, `--secondary`, `--accent`, `--border`, `--input`, sidebar
   tokens) shares hue 90 with low chroma. The grain overlay is removed.
   Dark mode uses the same hue at low lightness instead of the old blue
   tint (hue 262).
3. **Two surfaces.** `--background` is the paper page (queue, dossier,
   header). `--card` is the lighter working surface: the thread pane,
   dialogs, popovers.
4. **Mono is Geist Mono** (`@fontsource-variable/geist-mono`), the pair of
   the nova preset's Geist, via `--font-mono`.
5. **`theme-color` follows `--background`**: `#f5f3ed` light, `#0d0c0a` dark.

Resulting contrast on the light page: muted text 5.4, `--human` 5.1, `--ok` 5.6,
`--patient` 6.1, `--destructive` 4.9; dark all above 6.

## Consequences

- New shadcn primitives pick up the warm neutrals with no per-component
  overrides.
- Queue, thread, dossier and login layout changes are separate increments
  under this ADR; they add no tokens.
- Gate findings lead the dossier only while the case is open. On a DONE
  case, or one with a visible operator close, they are history and stay
  under Lectura.
- Debug folds in the agent Sheet stay native `<details>` (ADR 0048 point 3,
  and find-in-page reaches them); the summary hides the UA marker and uses a
  lucide chevron instead. Radix Collapsible is not used for them.
