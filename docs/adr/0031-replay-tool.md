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

By the time this shipped, two earlier increments of the same plan had
already merged and this branch was rebased onto each in turn:

- **Increment 0** (ADR 0029): the order-negation veto and the Jev/TypeSafe
  shadow classifier. The harness has to guarantee it never calls TypeSafe,
  on top of never calling WhatsApp/LabWin/S3/Anthropic.
- **Increment 1** (ADR 0030): `_decide` gained a `proposal: TurnProposal |
  None` parameter, fed by a new `interpret_turn` LLM call
  (`_maybe_interpret_turn`, run once per text turn before `_decide`) and the
  sin-orden branch moved from a Haiku prompt hint to a code-level derive
  (`ORDER_SIN_ORDEN_REPLY`) checked before the photo-invite branches, across
  `INICIO`/`CONSULTA_GENERAL`/`ESPERANDO_ORDEN`.

Each rebase forced a real change here, not just a merge: `TodayDecideBrain`
now calls `_maybe_interpret_turn` itself and passes its result into
`_decide` (§1); `StubLLM` gained `interpret_turn`; and the fixture 2
thread (the real "no tengo orden, es para un ADN" conversation) was rewritten
twice — once when increment 0's veto landed and stopped it from mis-inviting
a photo, again when increment 1's sin-orden branch made it derive outright
instead of falling through to general chat. ADR numbers moved twice for the
same reason (0029 → 0030 → **0031**, each time a step ahead of this one on
`main`).

**No test suite exists** (deleted 2026-08-22) and this ticket does not
restore it (AGENTS.md, "no tests written or run"). This tool is explicitly
carved out as an operations script, not a test — it never asserts, it
prints a diff for a human to read.

## Decisions

### 1. Runs today's code, not a copy of it

`scripts/replay/brain_today.py`'s `TodayDecideBrain` calls
`InboundService._decide`, `._maybe_interpret_turn` and `._route_extraction`
directly — private methods, reached on purpose. `app/services/inbound.py` is
not touched by this ticket (explicitly out of scope). `TodayDecideBrain.decide`
calls `_maybe_interpret_turn` itself, once per text turn, immediately before
`_decide` — the same order `handle()` uses — and passes the resulting
`TurnProposal | None` into `_decide`'s `proposal` parameter (ADR 0030).
Every side effect these methods can reach is already constructor-injected on
`InboundService` (`llm`, `knowledge`, `patient_lookup`, `gates_reader`,
`write_order`, `extraction`, `jev`), so replay only had to supply
stubs/fixtures for each, in `brain_today.build_inbound_service`:

| Dependency | Replay stub | Why |
|---|---|---|
| `llm` | `StubLLM`, one class backing both `off` (default) and `cached` / real `LLMProvider` (`live`) | `--llm live\|cached\|off` — see §3 |
| `knowledge` | `FixtureKnowledgeProvider` — a small local JSON for coverage, the real `KnowledgeProvider` reading `data/studies_mock.csv` for studies | Coverage lives on a Google Sheet unreachable from this VM and must not change a past replay's answer; studies are already a local file, no reason to stub what is not a network call |
| `patient_lookup` | `lambda *_: "unavailable"` | No LabWin reads |
| `gates_reader` | `None` | No LabWin reads; gates are skipped entirely (see §4, a real limitation, not simulated) |
| `write_order` | raises if ever called | The only caller is `process_labwin_create` (outbox worker), never `_decide` — a safety net, not expected to fire |
| `extraction` | `object()` | `_decide`'s image branch only checks it is not `None`; the real vision call happens once, historically, and its output is reused (see §2) |
| `jev` | `None`, explicit | ADR 0029's shadow classifier. Its only call site is `handle()`'s `_schedule_jev_shadow`, scheduled *after* `_decide` returns — replay never calls `handle()`, so this is already unreachable, but it is wired to `None` explicitly rather than relying on that call graph never changing. TypeSafe must never see a byte of a replayed conversation, whatever `--llm` is set to. |

`StubLLM` implements all three methods `_decide`'s reachable code can call on
an LLM — `interpret_turn` (ADR 0030), `converse`, `classify_deviation` — so
`_maybe_interpret_turn` always has something to call and never falls back to
its own "interpreter not wired" path, which would silently under-exercise
the pipeline compared to a real deployment.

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

One class, `StubLLM`, backs both `off` and `cached` — the only difference is
cache-miss behaviour (below) — plus a small keyword fallback
(`interpret_turn`'s neutral `TurnProposal`, `converse`'s keyword rules,
`classify_deviation`'s constant "otro"), good enough to keep `_decide_text` /
`_answer_deviation` / `_maybe_interpret_turn` exercising real branches, not
good enough to match what Haiku actually said or read in a real historical
turn. Every fixture turn whose old_reply depended on the real LLM is marked
`old_reply: null` with a note, rather than an invented quote — the summary
counts it "unknown", never "same" or "different" by accident.

`--proposals-cache` is a JSON file keyed by `wa_message_id`, each entry a
dict of up to three kinds (`interpret_turn`, `converse`,
`classify_deviation` — see `llm_stub.py`'s docstring for the exact shape).
`off` (default) checks it when given and falls back to the keyword stub
silently on a miss; `cached` does the same lookup but logs
`replay.llm_cache_miss` first, so a cache built for one run and reused for
another shows exactly which turns it does not cover instead of quietly
degrading. Neither mode calls Anthropic. There is nowhere to *fill* this
cache from yet in an automated way: `turn.proposal` (ADR 0030's structured
read of every text turn) logs to structlog, not to a queryable store, so
populating `--proposals-cache` today means hand-exporting log lines into the
documented shape. The flag exists so that the day a proper export exists,
filling the cache is that export, not a new code path here.

`live` builds a real `LLMProvider` from `Settings` (requires
`ANTHROPIC_API_KEY`) and calls it for text turns only (`interpret_turn`,
`converse`, `classify_deviation`), never vision — see §2.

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

### 6. FSM simulation duplicates two small pieces of `handle()` / `_apply_decision`

Per-turn state is not persisted anywhere (`conversations.state` is the
*current* state only), so replay has to compute its own trajectory from
`ConversationState.INICIO` forward. `engine.replay_conversation` therefore
re-implements two checks — both pure domain logic, no I/O — so a decision
`_decide` returns is applied exactly as the real pipeline would, without a
session, a lock, or an outbox:

- The fail-closed transition check (ADR 0017, `can_transition`) and the
  derive-reply fallback (`handoff.DERIVATION_REPLY`), from `_apply_decision`.
- `handle()`'s `HUMAN_STATES` gate: once the simulated state lands in
  `DERIVADO_HUMANO` or `CONTROLADO_POR_HUMANO`, every later turn in that
  conversation is recorded as silenced (`new_reply=None`) without ever
  reaching `brain.decide` — added after rebasing onto increment 1 made this
  reachable in a fixture (a message the patient sends right after being
  derived must show up as "the code stayed silent", not as if it had been
  routed and answered again).

This is the extent of the duplication in the tool; everything else reuses
the real pipeline's own code.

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
  Verified manually, against the code as merged through increment 1: fixture
  mode end to end (3 fixtures, 20 turns, `same=15 different=1 unknown=4
  new_derives=1 lost_derives=0 re_asked_slots=5` — the one new derive is
  fixture 2's sin-orden thread now deriving where it used to fall through to
  general chat, a real improvement, not a regression); `--llm cached` with a
  small hand-written `--proposals-cache` (one `converse` entry, one
  `interpret_turn` entry) hits both correctly and logs `replay.llm_cache_miss`
  for every other turn; two DB-mode runs against hand-seeded local
  conversations — a photo flow (`same=2 different=1`, the one difference
  being the fixture's fake sede list not matching the real seeded tenant's
  three sedes, expected) and a sin-orden thread (`same=1 different=0
  new_derives=1`, exact string match against the real `ORDER_SIN_ORDEN_REPLY`
  constant); the read-only assertion accepts a genuinely read-only session
  and a raw write against that same engine is rejected by Postgres itself;
  `--unmask` toggles DNI/phone masking in the same run; missing
  `REPLAY_DATABASE_URL` and an unknown `--tenant` both exit with a one-line,
  actionable error. `ruff check` / `ruff format --check` clean on the whole
  tree.
