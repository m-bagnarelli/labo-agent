# ADR 0087 — Throttle panel logins

**Date:** 2026-10-19 · **Status:** accepted · **Roadmap:** Operator panel
**Amends:** ADR 0028 (login) · **Amended:** 2026-10-21 (a cap per username across IPs)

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

- Someone else failing logins from another IP cannot lock an operator out
  (reversed by the 2026-10-21 amendment below); an office behind one IP shares
  the 30-per-15-minutes budget.
- A stuck user waits 15 minutes; locally, `DELETE FROM login_attempts`.

## Amendment 2026-10-21 — a cap per username across IPs

**Context.** The two caps above are per (username, IP) and per IP. A guess at one
account spread over many IPs (one or two tries from each) passed both. And the IP
is whatever `X-Real-IP` says: we assume Railway's edge overwrites a value the
client sent, but have not verified it; if it did not, a caller could pick a new
IP per try and both caps would never trip.

**Decision.** A third cap: a try is also refused when the same username failed
**10 times in the last 15 minutes from any IP**, counted since that username's
last success from any IP. Ten is twice the per-(username, IP) cap, so a person
mistyping on two devices hits that one first. It is a sliding window like the
others: a refused try is not recorded, so the account frees itself 15 minutes
after the tenth failure if nobody keeps trying. How the IP is read does not
change (`client_ip`, decision 3); this cap is the one that holds whatever the
header says.

**Consequences.** This reverses the first consequence above: someone who knows
an operator's username can now keep that account throttled from anywhere, at
the cost of about ten tries per 15 minutes, for as long as they keep at it. That
is the usual trade of a per-account limit (no permanent lockout, no admin reset
needed). Meanwhile the operator waits, another admin is unaffected, and the
bearer `ADMIN_API_TOKEN` remains the break-glass.
