# Replace DRY_RUN with an explicit `writes_paused` brake

`DRY_RUN` mixed three things: suppressing writes, turning the pre-write gates
report-only, and (after ADR 0100) deciding the patient's closing. It has no
legitimate remaining use — staging writes to the mock, a laboratory without the
API is `has_labwin_api: false`, and production never wants writes suppressed —
and it can silently reach a state that tells a patient «recepción lo termina de
cargar» in a laboratory that does have the API. ADR 0101.

## Specs

- **S1** (the brake exists and is explicit). Mariano 2026-10-24: «Prefiero que lo
  reformulemos a un writes_paused que funcione como un flag de emergencia.» Two
  environment variables, no deploy and no `tenants*.json` edit to flip them:
  `WRITES_PAUSED=true` pauses every laboratory, `WRITES_PAUSED_TENANTS=slug1,slug2`
  pauses the named ones. Chosen scope: «Global + por laboratorio».

- **S2** (what it suppresses). A paused laboratory performs **no** LabWin write.
  The order is still validated and prepared: the case ends in `DERIVADO_HUMANO`
  (the universal net, AGENTS.md principle 3), with the patient told a person will
  take over (`derive_to_human(notify=True)`), never the preingreso copy and never
  «quedó registrada». Its audit row records status `paused` — not a failure.

- **S3** (gates always block). `gates_report_only` disappears with `DRY_RUN`:
  a critical finding, or tables that cannot be read, always derive. Principle 2:
  if something does not validate, derive — never a doubtful write.

- **S4** (one source of truth for writing). `Tenant.will_write(paused)` is
  `has_labwin_api and not paused`; the pause predicate lives in `Settings`
  (`writes_paused_for(slug)`), so the rule is written once.

- **S5** (docs and ADR). ADR 0101 records the decision (amends 0018); `.env.example`,
  README, architecture, runbook, changelog, roadmap, ADR index and AGENTS.md
  follow.

## Tasks

- **T1** · S1,S4 · config + tenant predicate + pure tests + ADR 0101.
- **T2** · S2,S3 · wiring: `process_write` paused branch, remove
  `gates_report_only` from engine/tools/main, outbox passes the settings.
- **T3** · S5 · docs.

## Log

- **L1** (Mariano, verbatim): «Es que funcionalmente, lo necesitamos en verdad? En
  staging nunca vamos a escribir en el labwin real, es al mock. y en produccion
  diria que jamas vamos a querer "apagarlo". Entonces no veo la utilidad, a menos
  que este obviando algo.»
- **L2** (Mariano, verbatim): «Prefiero que lo reformulemos a un writes_paused que
  funcione como un flag de emergencia.»
- **L3** (decision): scope global + per-laboratory via environment variables
  (a `tenants*.json` field would need a commit and a deploy, which is not a brake).
- **L4** (decision): the patient is told the truth through the universal net, not
  the preingreso copy — a paused laboratory with the API has no reception flow
  expecting a manual load.

## Status

**All three tasks done (2026-10-24), one commit: `a339f1a`.**

- W1 settings + `Tenant.will_write(paused)` + `Settings.writes_paused_for` + ADR 0101
- W2 wiring: paused branch in `process_write` (no closing, derives with the notice,
  audits `paused`), `gates_report_only` removed from engine/tools/main, outbox
  passes the settings; `golden` and the test settings drop the flag
- W3 docs: `.env.example`, README, architecture, glossary, database, changelog,
  roadmap, ADR index (amends 0018), AGENTS.md principle 7

**Checks:** 126 passed; `ruff` clean on `app/`, `tests/` and `scripts/`.
`assess` over `f7fa582..a339f1a`: risk medium, nativeRisk medium,
**reviewDue false** (`under_budget`) — no native review for this candidate; the
writer's self-verification stands.

**Not run:** golden (costs credits, declined 2026-10-24). Its script call was
updated to `writes_paused=False`, which keeps the written path it exercises.

**Delivery — done (2026-10-24), after one incident.** PR #206 was merged 30 seconds
after #205, and it landed **on its own base branch** (`feat/preingreso-no-labwin-api`),
which had already entered `main` as a squash: `main` did not contain ADR 0101.
Verified with `git merge-base --is-ancestor` rather than trusting the PR state, and
recovered with PR #207 — a cherry-pick of the merged content (`f9e167a`) onto `main`,
one commit, same content. `main` is `99f789f`; `git` confirms ADR 0101,
`Tenant.writes_blocked_reason` and `Settings.writes_paused` are there and `dry_run`
is gone. `DRY_RUN` was then deleted from Railway in both environments.

**Merge-order lesson:** a stacked PR must wait for its base to reach `main` (or the
base branch must be deleted) before it is merged; merging both back to back races
the retarget. From now on: delivery is verified with `git merge-base`, never by the
PR's `MERGED` badge.

### Follow-up: the blocked-reason refactor (`7cd1b20`)

The branch-wide native review (`review-09a976414050f044`, 4/4 lenses, approved and
burned) raised three informational findings — R2-001 readability, R3-001 and
R3-002 reliability — all inside `process_write`. They are the third review in a row
to flag that area, so the cause was treated as real even without the finding text:
the write predicate was spelled twice (`has_labwin_api` in both `paused` and
`will_write`) and `paused` meant two things depending on the reader.

`Tenant.writes_blocked_reason(paused)` now names it once — `preingreso` for a
laboratory without the API (even while paused), `paused` for the brake, `None` when
the write happens — and the audit status, the closing and the transition all read
that one value. Behaviour unchanged; 128 passed, with two new tests pinning the
reason and asserting the write and its block are never both true.
`assess` over `48e8f7e..7cd1b20`: 52 lines, `reviewDue: false` (`under_budget`).

The delta was then reviewed anyway, on its own range (`review-45e0ef81ad37e3a3`,
base `48e8f7e`, 68 lines, lenses risk/readability/reliability, 3 runs): **approved
with no findings at all**. Three lenses had flagged that block across the two
previous reviews; after the refactor none did. Same model, so this is a signal,
not a proof — but it is the evidence the refactor was aimed at.
