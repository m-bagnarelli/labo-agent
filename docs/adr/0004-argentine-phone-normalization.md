# ADR 0004 — Normalize Argentine WhatsApp ids before sending

**Date:** 2026-08-08 · **Status:** accepted

## Context

Inbound webhooks identify the sender by their WhatsApp id. For Argentine mobiles that id carries a `9` between country code and area code which is not part of the dialable number: a message from +54 11 3079-9821 arrives as `5491130799821`.

Replying to that exact string is rejected by the Cloud API. Verified empirically against the live test number: sending to `5491130799821` returned `(#131030) Recipient phone number not in allowed list`, while `541130799821` was accepted and delivered (confirmed by the delivery-status webhooks that followed).

The error code is misleading — it reads as an allowlist problem, and the recipient *was* correctly allowlisted and verified. Meta's own panel could message the number; only our sends failed.

## Decision

`to_sendable_phone()` in `app/providers/whatsapp.py` strips the `9` from ids matching the Argentine mobile pattern (`549` + 10 digits). It is applied at send time only.

Conversations keep storing the raw WhatsApp id (`conversations.wa_phone`), because that is the identity Meta uses to correlate future inbound messages. Normalization is a wire-format concern of the Meta provider and stays there.

## Consequences

- Replies to Argentine patients work. Numbers from other countries pass through untouched (Brazilian mobiles are also 13 digits but start with `55`, so the `549` prefix check is what keeps them safe).
- Mexico reportedly has an analogous quirk with an extra `1`; not implemented, as we do not serve it. Add a branch to the same function when needed.
- If Meta ever accepts the raw id, this becomes a harmless no-op rather than a breakage.
