# ADR 0061 — Conversational core: the model converses with tools, code keeps the form and the write

**Date:** 2026-09-23 · **Status:** accepted  
**Supersedes:** ADR 0030 (turn interpreter), 0032 (scratchpad), 0033 (`decide()` / `render()`), 0042 (dual hours+study rule), 0043–0045 (compose from a brief, no-regreet, slot libretto), 0047 (in-flight silence as a policy branch), 0008 (deterministic injection pre-filter, patient path only)  
**Amends:** AGENTS.md principle 1; ADR 0034 (collapsed FSM), ADR 0003 (outbox claim becomes a lease)  
**Keeps:** outbox + `SKIP LOCKED`, `labwin_writes` audit, pre-write gates, intake payload, vision extraction, `DRY_RUN`, operator take/return, `mock_labwin`  
**Amended by ADR 0109 (2026-12-17):** `confirm_order`, the summary and its fingerprint guard are removed; `complete_request` on an order closes it straight to the preingreso, and nothing sets `READY`.

## Context

The architecture review of 2026-09-23 found that the complexity of the
agent does not come from the number of model calls. It comes from a
hand-written dialogue manager: `decide()` and its mixins, `pending_question`
/ `pending_confirm`, per-slot attempt counters, word sets for "sí"/"no",
order-negation dictionaries, and a compose prompt that is ~20 prose branches
with exact sentences pinned by ADRs 0054–0059. Request facts live in four
places (scratchpad, `requests.slots`, flat `context` keys, extraction). Every
new real-world phrasing became a patch and an ADR, and the flow is no longer
readable anywhere.

The same review found runtime bugs the redesign must remove, not port:
inbound runs in `BackgroundTasks` (a restart between Tx1 and Tx2 drops the
turn), two messages in a burst are decided on the same snapshot with no
version check, slow outbox items run serially and block every send, and the
slow-item claim is not durable across two workers.

The project is in development; nothing depends on the current behaviour.

## Decision

### 1. One model call per turn, with tools

A patient turn is one conversation with `claude-sonnet-5` (effort `low` to
start, tuned against the golden set). The model receives:

- a **stable system prompt** (who the desk is, the lab, its sedes, how the
  desk works, tone), cached;
- the **whole conversation** as real `user`/`assistant` messages, rendered
  deterministically and append-only (no timestamps, no re-truncation), so
  the prefix caches; operator messages are included;
- a **state block** in the last user message: what the form holds and what
  `missing()` says is still needed. (Sonnet 5 has no mid-conversation
  `system` role, and changing the top-level system would invalidate the
  cached history.)

Tools (all `strict: true`):

| Tool | Code does |
|---|---|
| `record_field(field, value)` | `insurer` (exact/prefix against the sheet; ambiguous → re-ask openly, unknown → "we don't take it", ADR 0050/0051), `particular`, `sede` (id or tenant tokens), `dni` (7–8 digits, vetoed next to "tel"/"credencial"), `has_order`. Invalid → error result + per-field attempt counter; the **code** derives when the budget (3) is spent. |
| `record_practices(names)` | Walk-in only (the photo is authoritative for practices). Categories are not studies; every name must match Nomen (cached tables) or nothing is recorded. |
| `lookup_coverage(insurer, practice?)` | Accepted / not / ambiguous, and for a named study the sheet verdict (covered / conditioned / unknown). A conditioned excerpt is appended verbatim by code. |
| `opening_hours(sede?, weekday?)` | Curated hours (and address), appended verbatim by code. |
| `preparation()` | All-or-nothing for the form's studies; appended verbatim by code. |
| `complete_request()` | Terminal. Only when `missing()` is empty. Walk-in → closing template, `DONE`, no write (ADR 0060). Order → pre-write gates, then the summary **template**, form `READY`, fingerprint and `summary_sent_at` stored. |
| `confirm_order()` | Terminal. Only when the summary was sent before this turn started, a patient message arrived after it, and the fingerprint is unchanged. Enqueues the LabWin write. |
| `hand_off(reason)` | Terminal. Derives with the handoff template. |

Tool calls mutate an **in-memory form only**. Outbox rows, the LabWin
enqueue and state changes happen in the single apply transaction at the
end of the turn. At most 4 tool iterations per turn. A terminal tool ends
the turn and its template is the outbound message; the model's free text in
that turn is dropped (never two bubbles).

### 2. Templates for messages with consequences

Photo ack, confirmation summary, closing (written order or walk-in) and the
handoff notice are code-owned Spanish templates. The model writes free
conversation only.

### 3. One form, one source of truth

`requests.slots` is the only store of request facts, each with source
(`stated` / `from_order`) and time. `missing()` is computed by code. Attempt
counters and the confirmation hash live on the request. The scratchpad and
the flat `context` keys go away.

### 4. Photos do not go through the model

An image enqueues extraction (vision stays `claude-sonnet-4-5`) and sends
the ack template. The extraction outcome is written to the form as
`from_order` and triggers a turn with one fixed-format event message
("the order was read: …"), so the model continues from there.

### 5. Turn runtime

The webhook inserts the message (dedupe on `wa_message_id`) and a
`conversation_turn` job in one transaction, then returns 200. A unique
partial index allows one pending turn job per conversation. The worker
leases the conversation, gathers every unanswered patient message (bursts
become one turn), runs the turn, and applies it with an optimistic version
check on `conversations`. A message that lands while a turn is running
creates a new pending turn, which the worker only claims once the running one
finishes (head-of-line per conversation). A transient model failure
retries the job with backoff and derives only on the last attempt.

Outbox items get a real lease (`processing` + `locked_until`); slow items
run concurrently under a semaphore. This makes two workers safe.

### 6. Principle 1, restated

The model converses and asks for validated reads and annotations through
tools. Every write passes a confirmation the code enables; the model can
never trigger a write on its own, and it never talks to LabWin.

### 7. Injection

The deterministic pre-filter (ADR 0008) leaves the patient path: it
swallowed answers to closed questions (audit B12). With validated tools
and a code-gated write, an injection can change wording, not data.

### 8. Verification: golden conversations

Tests stay deferred, but the redesign ships with a golden set of 25–40
scenarios (bursts, "Sí!", corrections, typed DNI vs OCR, sin orden,
particular, unknown insurer, unreadable photos, take/return, restart
mid-turn). They are graded on outcomes, never on wording: final form,
write / derive / closing, turns to completion, no unmatched study claimed,
no price stated. Run with the live model at the close of each increment.

### 9. Observability

`turn_debug` stores the per-turn tool transcript (calls, inputs, results),
with digit runs masked in tool inputs as well as text, in Langfuse too. The
dossier's "Agente" section shows that transcript.

## Consequences

- Deleted: `turn.py`, `turn_slots`, `turn_faq`, `turn_parse`, `turn_types`,
  `brief`, `compose`, `render`, `prompts/compose`, `prompts/turn`,
  `prompts/deviation`, `prompts/consulta_general`, `order_intent`,
  `domain/acts`, `domain/reply`, `domain/turn`, `domain/scratchpad`, Jev
  (`typesafe`, `jev_agreement`), and most of `inbound.py`. Estimated −4,000
  net lines.
- The conversation is no longer fully deterministic: question order and
  wording vary. The golden set, not the code, is where that is checked.
- The prompt must describe the job, not accumulate cases. Hard rules belong
  in tools.
- One Sonnet 5 call per turn instead of two Haiku calls in series. Cents
  per conversation; latency to be measured.

## Alternatives considered

**Keep `decide()` and fix it (templates + single store + turn queue).**
Removes the bugs but keeps the hand-written dialogue manager, which is the
source of the complexity.

**RAG over the knowledge.** The knowledge is small and structured; exact
lookups already exist. RAG would reintroduce fuzzy matching (ADR 0049).

**A summarization call per turn.** Conversations are short; the full thread
fits. A summary on handoff for the operator may come later, off the
patient path.
