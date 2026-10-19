# ADR 0085 — Operator accounts, «Mi perfil» and per-operator control

**Date:** 2026-10-18 · **Status:** accepted · **Roadmap:** Operator panel
**Amends:** ADR 0028 (accounts are created in the panel; deactivation; forced password change), ADR 0007 (who wrote a human message), ADR 0065 (who may finalize a taken case)

## Context

ADR 0028 gave each laboratory N operators, but adding one was a hand-written
row with a scrypt hash, nobody could see their own account or change their
password, and «Tomar control» was global: `take_control` moved the
conversation to `CONTROLADO_POR_HUMANO` without recording who, so any
operator could write in it or give it back. Human messages are stored as
`source = "human"` with no author, the leftover ADR 0007 and 0028 named.

## Decision

**1. Accounts carry a display name, a forced change and a deactivation.**
`operators` gains `display_name` (what the panel shows: «Tomada por Ana»;
existing rows took their username), `must_change_password` and
`disabled_at`. `username` never changes: the session cookie carries it.
Accounts are deactivated, never deleted — coverage revisions, synonyms and
case resolutions point at them.

**2. A deactivated account is out at once.** Login answers a deactivated
account like a wrong password, and the cookie lookup refuses it on the next
request (deactivating does not change the hash, so the MAC alone would still
pass).

**3. A temporary password closes the console until it is replaced.** While
`must_change_password` is set, every `/admin/*` endpoint answers 403
`password_change_required` except `GET /admin/session`, `/admin/logout` and
`/admin/profile*`. The server enforces it, not only the SPA. `POST /admin/login`
returns `must_change_password` so the SPA asks for the new password first.

**4. «Mi perfil» is every operator's** (`/admin/profile`): username, display
name, role, laboratory, since when; rename; change the password with the
current one (at least 10 characters, different from the current). A change
re-signs the caller's cookie in the same response — the new hash changes the
fingerprint (ADR 0028), which ends every other session of the account but not
the one that saved. The bearer has no profile.

**5. A laboratory's admins create operators, never admins** (increment 2).
Under `/admin/config/operators`, behind the same admin gate as configuration
(the bearer stays out, ADR 0067 §6). Create, issue a new temporary password,
rename, deactivate or reactivate — only `role = operator` rows of their own
laboratory; admins (themselves included) are listed, not edited, and another
laboratory's row is 404. The server generates temporary passwords (12
characters without look-alikes such as 0/O or 1/l) and returns each once, in
the response that set it; only the hash is stored. A username is 3–64 letters,
digits, dot, dash or underscore, and one taken by another laboratory is a
generic 409 `username_taken` that does not say where.

**6. A taken conversation belongs to one operator** (increment 3).
`conversations.controlled_by_operator_id`. Any operator may take a conversation
another holds — the panel shows «Tomada por Ana» and asks before taking it
away — but only the holder writes to the patient, gives it back or finalizes
it from `CONTROLADO_POR_HUMANO`, or picks its practices (which resumes the
bot). Taking sends the holder the panel showed (`expected_holder`); if it
changed meanwhile the server answers 409 `holder_changed`, so nobody takes a
conversation from someone they did not see. Writing needs the conversation
taken by the caller (409 `not_taken` / `not_holder`, with who has it). Taking
and writing need an operator session; the bearer may still give back or
finalize (break-glass). Every state change goes through
`ConversationRepository.set_state`, which clears the holder when the
conversation leaves `CONTROLADO_POR_HUMANO`. The queue splits «Tomadas por
vos» from «Tomadas por otros» (with the holder's name).

**7. Each human message records its author** (increment 4):
`messages.operator_id`, carried through the outbox payload.

## Consequences

- Locked-out admins come back through the env seed: `seed_tenants` re-enables
  the demo operator and clears its forced change.
- Once increment 2 ships, adding an operator no longer needs a database row by
  hand (ADR 0028's recipe).
- Rows taken before increment 3 have no holder: anyone may give them back;
  to write, an operator takes them first.
