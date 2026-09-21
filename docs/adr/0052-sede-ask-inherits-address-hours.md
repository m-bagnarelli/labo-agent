# ADR 0052 — Open sede ask inherits address and hours

**Date:** 2026-09-21 · **Status:** accepted  
**Amended by:** ADR 0055 (hours line: weekday case and am/pm at display)  
**Amends:** ADR 0044 (`cite_verbatim` was hours / sheet / prep, not the sede ask)  
**Does not change:** Slot policy (open vs confirm-inferred), WhatsApp interactive
lists, FSM, LabWin writes.

## Context

The open sede question listed names in compose (`sede_names` on `AskSlot`)
and omitted the curated address and `opening_hours` already on each tenant
branch. Live copy was “¿En qué sede…? Tenemos Sede Centro, Sede Norte y
Sede Sur.” with no where / when.

## Decision

`AskSlot(sede, open)` carries `sede_sheet`: one inherited blob per branch
(name, then address if set, then hours if set). `build_reply_brief` puts
that blob in `cite_verbatim` and does not send `sede_names` to compose.
Compose asks which sede and stops; `render()` appends the sheet.

Confirm-inferred sede stays a yes/no on the name. Interactive WhatsApp
buttons / lists are out of this increment.

## Consequences

- LAB DEMO paste: Centro / Norte / Sur with the strings in
  `tenants.staging.json`, not rewritten by Haiku.
- Empty address or hours on a branch are omitted, not filled with
  placeholders.
