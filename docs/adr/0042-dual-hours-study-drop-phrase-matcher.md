# ADR 0042 — Drop the positive order-phrase matcher; dual hours+study is code

**Date:** 2026-09-20 · **Status:** accepted  
**Amends:** ADR 0029 (positive `_ORDER_PHRASES` as photo invite), ADR 0030
(`detect_order_intent` as a turn extractor)  
**Does not promote:** Jev remains shadow-only

## Context

Live LAB DEMO turn: «Me tengo que hacer un hepatograma. Puede ser el sábado?».
Haiku labelled `faq_hours` and extracted `practices: ["hepatograma"]`. Code
answered with the unfiltered three-sede hours dump. Norte’s curated string
already includes Saturday 8:00–11:00; Centro and Sur are weekday-only. The
patient had to read the list. The hepatograma was saved on the scratchpad.
No photo invite fired — `detect_order_intent` missed “hacer un hepatograma”
because the positive list wanted `hacerme` + a generic target.

The positive dictionary (`_ORDER_PHRASES`, `_INTENT_VERBS`) is the same
family that invited a photo on “no tengo orden” (ADR 0029). Growing it to
catch “me tengo que hacer un hepatograma” would hijack this hours turn.
Haiku `TurnIntent` is already the message kind; Jev Choice stays in shadow
(ADR 0038 / 0041).

## Decision

**1. Drop the positive phrase matcher.** `detect_order_intent` and its
phrase/verb lists are gone. `decide()` invites a photo and opens
`order_photo` only when Haiku `intent == order_photo`, the message is not
order-negation, and `has_order` is not false. `detect_order_negation` stays
as the code slot/veto.

**2. Dual hours + named study is code.** If the turn names a study (Haiku
`entities.practices` or already on the scratchpad) **and** is asking hours
or a weekday, `decide()` answers hours, persists the name (inbound capture
already wrote it; this path must not drop it), stays `INICIO`, and does
**not** emit `InvitePhoto` or open `estudio_sin_orden`. Match-before-claim
(ADR 0037) does not run on this turn: saving the string is enough; do not
claim “hacemos hepatograma” unless Nomen already matched on another path.

**3. Weekday filters sedes.** Parse sábado/lunes/… against each sede’s
`opening_hours` (including “Lunes a viernes”). If a weekday is named, only
sedes whose curated string includes that day are listed, quoting the
inherited window — never invented hours. No weekday → listing sedes is
unchanged. Saturday at LAB DEMO → Sede Norte, 8:00–11:00.

## Consequences

- “Tengo una orden” no longer invites a photo from a substring list; Haiku
  must read `order_photo`. A missed read stays in general FAQ instead of
  opening a pedido — cheaper than a false photo invite.
- “no tengo orden” is still a code veto, independent of Haiku.
- Jev is still not read by `decide()`.
