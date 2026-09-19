# ADR 0031 — Offline replay tool (mostrador increment 1.5 / plan "Phase 3")

**Date:** 2026-09-19 · **Status:** accepted

## Context

`propuesta-mostrador-final.md` requires an offline replay before increment 2
(the request-as-a-table redesign) ships: run the turn pipeline over real
conversations and diff it against what actually happened, so a behaviour
change is measured, not asserted. The assignment for this work used an
earlier phased draft of the plan (`mostrador-implementation-plan.md`,
phases 0–6) that numbers this same requirement "Phase 3"; the in-repo
roadmap, updated after increment 0 landed (ADR 0029), calls it "increment
1.5". Both names refer to the same deliverable — this ADR and the PR title
use "Phase 3" per the assignment, `docs/roadmap.md` uses "increment 1.5" to
match the rest of that section.

By the time this shipped, increment 0 (ADR 0029) had already merged: the
order-negation veto and the Jev/TypeSafe shadow classifier. Two
consequences for this tool: one fixture (the real "no tengo orden, es para
un ADN" thread) had to be rewritten mid-build once the veto it demonstrates
landed and stopped being a live bug; and the harness has to guarantee it
never calls TypeSafe, on top of never calling WhatsApp/LabWin/S3/Anthropic.

**No test suite exists** (deleted 2026-08-22) and this ticket does not
restore it (AGENTS.md, "no tests written or run"). This tool is explicitly
carved out as an operations script, not a test — it never asserts, it
prints a diff for a human to read.

## Decisions

### 1. Runs today's code, not a copy of it

`scripts/replay/brain_today.py`'s `TodayDecideBrain` calls
`InboundService._decide` and `._route_extraction` directly — private methods,
reached on purpose. `app/services/inbound.py` is not touched by this ticket
(explicitly out of scope). Every side effect those methods can reach is
already constructor-injected on `InboundService` (`llm`, `knowledge`,
`patient_lookup`, `gates_reader`, `write_order`, `extraction`, `jev`), so
replay only had to supply stubs/fixtures for each, in
`brain_today.build_inbound_service`:

| Dependency | Replay stub | Why |
|---|---|---|
| `llm` | `StubLLM` (off) / `CachedLLM` (cached) / real `LLMProvider` (live) | `--llm live\|cached\|off`, default off — see §3 |
| `knowledge` | `FixtureKnowledgeProvider` — a small local JSON for coverage, the real `KnowledgeProvider` reading `data/studies_mock.csv` for studies | Coverage lives on a Google Sheet unreachable from this VM and must not change a past replay's answer; studies are already a local file, no reason to stub what is not a network call |
| `patient_lookup` | `lambda *_: "unavailable"` | No LabWin reads |
| `gates_reader` | `None` | No LabWin reads; gates are skipped entirely (see §4, a real limitation, not simulated) |
| `write_order` | raises if ever called | The only caller is `process_labwin_create` (outbox worker), never `_decide` — a safety net, not expected to fire |
| `extraction` | `object()` | `_decide`'s image branch only checks it is not `None`; the real vision call happens once, historically, and its output is reused (see §2) |
| `jev` | `None`, explicit | ADR 0029's shadow classifier. Its only call site is `handle()`'s `_schedule_jev_shadow`, scheduled *after* `_decide` returns — replay never calls `handle()`, so this is already unreachable, but it is wired to `None` explicitly rather than relying on that call graph never changing. TypeSafe must never see a byte of a replayed conversation. |

Two methods are not constructor-injectable: `_latest_extraction` and
`_latest_order_id` read `self._sessionmaker` directly, to fetch the order row
a real, same-conversation earlier turn wrote. Replay never has a real order
row, so both are shadowed on the `InboundService` *instance*
(`service._latest_extraction = store.latest_extraction`) to read from
`ReplayOrderStore`, an in-memory dict this module owns. `sessionmaker` itself
is wired to `_ForbiddenSessionmaker`, which raises if anything else reaches
for it — turning a side-effect path this analysis missed into a loud crash
instead of a silent read.

### 2. Vision is never re-run

A photo's `_route_extraction` (sede/coverage routing after the vision call)
is reachable and useful to replay; the vision call itself is not re-run.
Reasons: it would cost a real Anthropic call per historical photo on every
run of a tool whose whole premise is "safe to run repeatedly, offline, by
default"; and the point of replay is the *pipeline*, not vision accuracy.
The extraction is instead read once — from the order row (DB mode,
`orders.extraction`, matched by `wa_message_id`) or from the fixture's
`stub_extraction` (fixture mode) — and fed to a synthetic
`"extraction_outcome"` turn inserted right after the image turn in the
reconstructed sequence. `models.ReplayTurn.type` documents this as
synthetic: it never arrives over WhatsApp.

### 3. `--llm live|cached|off`, default off, and what "off" costs

`off` (default) never calls Anthropic: `StubLLM` is a small keyword
classifier good enough to keep `_decide_text` / `_answer_deviation`
exercising real branches, not good enough to match what Haiku said in a
real historical turn. Every fixture turn whose old_reply depended on the
real LLM is marked `old_reply: null` with a note, rather than an invented
quote — the summary counts it "unknown", never "same" or "different" by
accident.

`cached` replays a `--proposals-cache` JSON dump keyed by `wa_message_id`,
falling back to the stub for a miss. There is nowhere to fill that cache
from yet: `turn.proposal` (Phase 1 of the wider redesign — one structured
LLM read of every text turn) is not logged anywhere persistent in today's
code, confirmed by grepping the tree before writing this. The flag exists so
that the day it is, filling the cache is a log export, not a new code path
here.

`live` builds a real `LLMProvider` from `Settings` (requires
`ANTHROPIC_API_KEY`) and calls it for text turns only, never vision — see §2.

### 4. Gates are skipped, not simulated

`gates_reader=None` makes `_run_gates` return `None` immediately — every
settled coverage passes gates in a replay run, whatever the real Nomen/
ObraSoc tables would have said. This is a real limitation, not a bug: gates
read LabWin, which replay must never touch, and simulating them would mean
carrying a second copy of `mock_labwin`'s tables that could drift from the
real ones. Consequence: replay cannot show a gate-blocked derivation that
never happened in the DB source; it can still show everything upstream of
gates (coverage matching, sede/DNI collection, confirmation copy).

### 5. The `Brain` seam

`scripts/replay/models.py` defines `ReplayTurn`, `Snapshot`, `Decision` (a
narrow, side-effect-free subset of `_Decision`) and a `Brain` protocol:
`async def decide(turn, snapshot) -> Decision`. `TodayDecideBrain` is the
one implementation this ticket ships. Increment 1's `decide()` /
`DialogueAct` split, and increment 2's `requests`-table policy, each need
only a new class implementing this protocol — `engine.py` (turn simulation),
`report.py` (Markdown/CSV), `metrics.py` (summary counts) and both loaders
(`fixture_source.py`, `db_source.py`) are unaware of which pipeline produced
a `Decision` and need no change.

### 6. FSM simulation duplicates one small piece of `_apply_decision`

Per-turn state is not persisted anywhere (`conversations.state` is the
*current* state only), so replay has to compute its own trajectory from
`ConversationState.INICIO` forward. `engine.replay_conversation` therefore
re-implements the fail-closed transition check (ADR 0017,
`can_transition`) and the derive-reply fallback (`handoff.DERIVATION_REPLY`)
— both pure domain logic, no I/O — so a decision `_decide` returns is applied
exactly as `_apply_decision` would, without a session, a lock, or an outbox.
This is the one piece of duplication in the tool; everything else reuses the
real pipeline's own code.

### 7. What "old" means, and why per-turn `old_state` does not exist

- **DB mode:** `old_reply` is the real outbound `messages` row(s) following
  an inbound one — genuine ground truth for what was actually sent, split
  correctly across a photo's two beats (the synchronous ack vs. the
  extraction outcome the outbox worker applies later). `old_state`
  per turn is **not tracked in the schema** (only the conversation's current
  state), so the report does not print a fabricated one — the per-turn state
  trace shown is always the replay's own simulated trajectory, and the
  derive-tracking counters compare only the two states that *do* exist:
  the DB's real final `conversations.state` vs. the simulation's final state.
- **Fixture mode:** `old_reply` is either a fixed string this project's own
  code emits deterministically for that exact input (traceable to the
  constant in `app/services/inbound.py`, safe to assert as ground truth even
  offline), or `null` with a note explaining why (almost always: it depends
  on the real LLM). Never an invented quote. See `fixture_source.py`'s module
  docstring.

### 8. Re-asked-slot detection reuses the code's own matchers

"The patient already said this" is computed by re-running
`app.services.inbound._extract_dni` / `_match_sede` — the exact functions
`_decide_datos_text` / `_decide_sede_text` use to parse a direct answer —
against every earlier turn's raw patient text. This means "already said"
means precisely what it would mean to that code, not a looser heuristic, at
the cost of one accepted false-positive shape: those matchers parse an
*answer*, not detect a mention, so "¿hasta qué hora en Wilde?" (a plain FAQ)
counts the same as "soy de Wilde" would. Documented in `metrics.py`,
accepted rather than special-cased — undercounting would hide exactly the
regression this counter exists to catch.

### 9. `scripts/replay/__main__.py`, not `scripts/replay.py`

The assignment named the entry point `scripts/replay.py` with helpers under
`scripts/replay/`. Python does not allow a module and a package of the same
name in the same parent package. The CLI lives at `scripts/replay/__main__.py`
instead, so `python -m scripts.replay` — the invocation that matters — is
unchanged.

### 10. Read-only, enforced at Postgres, not just by convention

`REPLAY_DATABASE_URL` is a separate env var from the app's own
`DATABASE_URL`, read directly via `os.environ` (this module does not import
`app.config.get_settings`, on purpose — it must never see the app's own
connection string). The engine is built with
`connect_args={"server_settings": {"default_transaction_read_only": "on"}}`,
an asyncpg session parameter Postgres honours regardless of the role's own
grants, and `assert_read_only` confirms `SHOW transaction_read_only` before
a single query runs. Verified live (not just read): pointed at the local
Postgres, a `CREATE TABLE` on the same engine raised asyncpg's
`ReadOnlySQLTransactionError` — see the PR's testing notes.

## What running the fixtures already found

Fixture 3 (sede + DNI stated in free text, then a photo, then a correction)
surfaced a real, previously-undocumented gap while this tool was being
built and manually traced against the code: `_decide_datos_text` /
`_after_dni` never write the chat-typed DNI back into
`conversations.context["order_document_number"]` — only the
*photo*-extracted DNI is persisted, in `_route_extraction` /
`_settle_coverage`. A correction that clears only the sede therefore still
re-asks the DNI too, because it was never actually stored, not merely
cleared. Recorded here rather than fixed: fixing `inbound.py` behaviour is
explicitly out of scope for this ticket. It is exactly the shape of finding
this tool exists to surface, cheaply, before increment 2's redesign has to
account for it (or re-introduce it).

## Consequences

- No dependency added: stdlib `csv`/`argparse`, and the project's own
  `sqlalchemy`/`pydantic`/`anthropic`.
- No change to `app/`, `mock_labwin/`, or any runtime behaviour. Everything
  lives under `scripts/replay/` plus this ADR, a README section, and one
  `AGENTS.md` bullet.
- This VM cannot reach staging (network policy) and this ticket does not add
  a way to. DB mode is written and exercised against the local Postgres
  (schema + `seed_tenants`, no live chats) with a synthetic conversation
  seeded and torn down by hand for the test; it is meant to be run by
  Mariano from his laptop against a **read-only** staging role.
- Gates are unexercised by replay (see §4) — a real, accepted gap, not a
  bug to file.
- No automated tests were written or run for this ticket (project rule).
  Verified manually: fixture mode end to end (3 fixtures, 20 turns,
  `same=15 different=1 unknown=4 new_derives=0 lost_derives=0
  re_asked_slots=5`); DB mode against a hand-seeded local conversation
  (`same=2 different=1`, the one difference being the fixture's fake sede
  list not matching the real seeded tenant's three sedes — expected); the
  read-only assertion accepts a genuinely read-only session and a raw write
  against that same engine is rejected by Postgres itself; `--unmask`
  toggles DNI/phone masking in the same run; missing `REPLAY_DATABASE_URL`
  and an unknown `--tenant` both exit with a one-line, actionable error.
  `ruff check` / `ruff format --check` clean on the whole tree.
