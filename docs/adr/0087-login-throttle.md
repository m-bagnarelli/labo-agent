# ADR 0087 — Throttle panel logins

**Date:** 2026-10-19 · **Status:** accepted · **Roadmap:** Operator panel
**Amends:** ADR 0028 (login)

## Context

With accounts created from the panel (ADR 0085) there are more logins and
temporary passwords, and `POST /admin/login` accepted unlimited tries. A hard
lockout (N failures lock the account until an admin resets it) would let
anyone lock a known username out on purpose.

## Decision

1. **A temporary throttle, no lockout.** Every try is a `login_attempts` row
   (case-folded username as typed — unknown names count —, IP, success,
   time). A try is refused with 429 `too_many_attempts` when, in the last 15
   minutes:
   - the same username from the same IP failed 5 times since its last
     success there, or
   - the same IP failed 30 times across usernames.
   It frees itself as the window passes; a refused try is not recorded, so
   waiting always works.
2. **Checked before the password.** A throttled try runs no password check
   and says nothing about the account.
3. **The IP is Railway's `X-Real-IP`.** The socket peer is Railway's proxy,
   the same for every caller; the edge sets `X-Real-IP` to the client. Without
   it (local runs) the peer is used.
4. **Rows live a day**, pruned on each recorded try. No new dependency, no
   Redis: Postgres, as the rest of the product.

## Consequences

- Someone else failing logins from another IP cannot lock an operator out;
  an office behind one IP shares the 30-per-15-minutes budget.
- A stuck user waits 15 minutes; locally, `DELETE FROM login_attempts`.
