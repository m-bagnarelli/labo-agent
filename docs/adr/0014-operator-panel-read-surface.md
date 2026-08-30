# ADR 0014 — Operator panel read surface: wait clock, dossier, signed media URL

**Date:** 2026-08-10 · **Status:** accepted

## Context

The Retool operator panel is being rebuilt against a denser three-pane design:
a queue prioritised by waiting time, the conversation thread, and a dossier
showing the extracted order. `/admin/*` exposed only what the F1 list needed —
phone, FSM state, last message — so most of the new surface had no data behind
it.

Two things made this more than "add fields to a response". The queue's headline
metric (how long someone has been waiting) had no honest source, and the design
shows several sections whose underlying data does not exist yet at all.

## Decisions

**1. `conversations.state_changed_at` is a real column, not a derivation.**
The queue sorts by waiting time. The only timestamp available was `updated_at`,
which every inbound message bumps — so a patient who keeps writing "hola?"
while waiting would look freshly arrived and sink to the bottom of the queue,
which is exactly backwards. The column is stamped in
`ConversationRepository.set_state`, the single chokepoint for FSM moves, and is
deliberately left alone when a state is re-applied to itself: re-entering a
state must not reset the operator's clock. Existing rows were backfilled from
`updated_at` as the best available approximation.

Deriving this from the message log instead was considered and rejected: "last
message that preceded a state change" is not recoverable, since the log does
not record state at all.

**2. Sections without data are not rendered, not stubbed.** The design shows
validation gates, structured coverage and patient history. When this ADR
landed, none of these had a source: nothing wrote `orders.validated_data`
(gates were still F2 *próximos*), `services/coverage.py` computed its match
transiently, and there is no patient table. **Amended 2026-08-30 (ADR 0023):**
the gates persist `validated_data` and the dossier now returns it, plus
`labwin_backend` / `labwin_write_status` so an operator can tell a mock
write from a laboratory one. Patient history is still omitted.

The API omits them and the panel does not draw them. Stubbing was rejected on
safety grounds, not aesthetics: a row of green checks under "Compuertas de
validación" tells an operator that validation passed. Showing that for gates
that never ran directly contradicts principio 2 — *si algo no valida →
derivar*. When F2 persists gates and coverage, the sections are added without
redesigning anything.

**3. Media is handed over as a presigned URL in JSON, and its key is recovered
by probing.** `/admin/media/{message_id}` returns `{"url", "expires_in"}`
rather than redirecting. A 302 was the first design and it is wrong here: every
`/admin` route requires the bearer header, and an `<img>` tag cannot send one,
so the browser would fetch the redirect unauthenticated and get 403 before ever
reaching the bucket. (A `curl -H Authorization` check passes and hides this
exactly because it sends the header the browser will not.) The presigned URL
authenticates itself, so the panel fetches it with the token and then puts it
straight in `<img src>`. Still not a proxy — the bytes go from the bucket to
the browser, and the app never holds an order photo in memory. Expiry is 5
minutes: the URL is minted per render, and a leaked one should stop working
fast.

The subtlety is finding the object. Per ADR 0009 bucket keys are *derived,
never stored*, and `messages.media_ref` holds **Meta's media id** — not a key.
The key is `{tenant_slug}/{wa_message_id}{ext}`, where `ext` comes from the
mime type, which is persisted nowhere. So the reader rebuilds every candidate
key (`media_key_candidates`) and `head_object`s until one exists.

Storing the key on the message row would have been simpler but breaks the
append-only message log (the key is only known later, when extraction
downloads the photo), and the mime type is not known when the row is inserted.
Probing costs at most four HEAD requests on a panel render — cheap enough that
neither a schema change nor an amendment to ADR 0009 is justified.

**4. The queue stays one query.** `sede`, the latest order's extraction and the
latest LabWin write's outcome are joined into the existing LATERAL query rather
than fetched per row. The panel lists hundreds of conversations; an N+1 here
would be felt immediately.

## Consequences

- The queue can group and sort honestly: `labwin_failed` splits "derivada a
  humano" into *talk to the patient* vs *load the order by hand*, which are
  different jobs for the operator.
- `state_changed_at` is only as good as the transitions that set it. Code that
  writes `conversation.state` directly, bypassing `set_state`, will not stamp
  it — `set_state` must stay the only path.
- A photo whose extraction is still running (or failed before upload) returns
  404 from the media endpoint. The panel must render that as "todavía no
  disponible", not as an error.
- The panel shows less than the design mock does. That gap is intentional and
  closes as F2 lands gates and coverage persistence.
