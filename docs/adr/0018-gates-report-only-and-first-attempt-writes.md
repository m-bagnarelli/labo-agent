# ADR 0018 — Absence is not prohibition: sheet defaults, empty gate tables, and first-attempt writes

Date: 2026-08-12
Status: accepted

## Context

Three separate findings from the same audit as ADR 0017 shared one shape: **code
was reading "we do not know" as "no"**, and each reading turned a gap in our own
configuration into a decision against the patient's order.

**1. A missing spreadsheet column blocked every order.** `_parse_coverage` built
each entry with `accepts_photo_order=_parse_bool(_cell(row, columns.get(...)))`.
When the client's sheet has no "acepta foto" column, `columns.get` returns None,
`_cell` returns `""`, and `_parse_bool("")` returns `False` — overriding the
model's own `accepts_photo_order: bool = True`. The F3.2 gates treat `False` as
"this coverage rejects photo orders" and mark the run critical, so **every order
derived to a human**, and the patient heard "hay algo que no me cierra para el
alta automático". A blank cell in an existing column did the same. `_map_headers`
only logged a warning.

**2. An empty LabWin table read as "everything is invalid".** `_run_gates` raised
`GatesUnavailable` only when the reader returned `None`. LabWin answering 200
with `RecordSet: []` produced `GateTables([], [], [])`, which is not None, so the
gates ran: every practice unmatched in an empty `Nomen`, the insurer not found in
an empty `ObraSoc`, `critical=True`. A failed read was reported to the patient as
a problem with their order. `gates.py`'s own docstring claimed the opposite
behaviour.

**3. Verify-then-create ran on the first attempt.** `create_order_if_missing`
asked "does this patient have a protocol in the last day?" before every write,
including the first. For anyone the laboratory served at the counter that
morning, the answer is yes — so the new order was **not created**, the unrelated
number was reused, the audit row recorded `success`, and the patient was told
"tu orden quedó registrada con el número N" while their practices never reached
LabWin.

Compounding all three: `gates_reader` is wired unconditionally in `create_app`,
and the laboratory's LabWin proxy is not reachable yet. The practical effect was
that the terminal state of the photo flow in staging was `DERIVADO_HUMANO`.

## Decision

**Silence means "no restriction", never "prohibited".**

`_parse_optional_bool` reads a hand-maintained yes/no cell as three-valued: True,
False, or None for "not stated". `accepts_photo_order` is only passed to
`CoverageEntry` when stated, so a missing column or a blank cell falls back to
the model default (True). Only an explicit negative ("no", "0", "false") blocks.

`labwin_code` keeps blocking when absent, now on purpose rather than by accident:
the ObraSoc number is required to write the order at all, so an insurer without
one genuinely cannot be automated. The missing-columns warning now names that
consequence (`blocks_orders=true`) so the cause is findable in the logs.

**An empty table is a failed read, not a verdict.** `GateTables.usable()`
requires `Nomen` and `ObraSoc` to have rows; `_run_gates` raises
`GatesUnavailable` when they do not. `Medicos` may legitimately be empty — an
unknown doctor is a warn, never a block.

**Gates observe where nothing can be written.** `InboundService` takes
`gates_report_only`, wired from `settings.dry_run`. When on, a critical finding
and an unavailable gate table are logged and the flow continues; the findings
are still persisted to `orders.validated_data`, so nothing is lost. When off
(production, `DRY_RUN=false`), the previous blocking behaviour is unchanged.

Tying it to `DRY_RUN` rather than to a new independent flag is deliberate: the
two can never disagree. Gates block exactly when a real write can happen, which
keeps AGENTS.md principle 2 ("si algo no valida → derivar, nunca un write dudoso")
literally true — there is no dubious write to prevent when no write occurs.

**Verify-then-create is retry-only.** `create_order_if_missing` takes a
keyword-only `verify_first` with **no default**, so every caller states its
intent; `write_order` passes `attempts > 0`. A first attempt creates. A retry
verifies, because there the same loose question is the right one: POST
/Pacientes is non-idempotent (AGENTS.md principle 5), a previous attempt may have
landed before the connection dropped, and a protocol from minutes ago is far
more likely ours than a coincidence.

## Consequences

- The photo flow can be exercised end to end in staging without LabWin. That was
  the point: F3.1–F3.3 are code-complete and were never executed, and no amount
  of reading substitutes for running them.
- A coverage whose sheet row says nothing is now accepted for photo orders. If
  an insurer really rejects them, the sheet has to say so. This trades a
  possible per-insurer rejection downstream for the removal of a total outage,
  and the sheet is the client's to maintain.
- `gates_report_only` is a second thing `DRY_RUN` controls. Anyone reading
  `DRY_RUN` as "only affects external writes" is now slightly wrong; the pairing
  is documented at both ends.
- Production behaviour is unchanged by the report-only work: `DRY_RUN=false`
  there, so gates block exactly as before.
- `create_order_if_missing`'s signature is a breaking change for any caller.
  There is one, plus the tests.

## Alternatives considered

**An independent `GATES_ENABLED` flag.** Rejected: a flag that can be set
inconsistently with `DRY_RUN` invites the one combination that must never exist —
gates off while real writes happen.

**Degrading `practice not found` to a warn permanently.** Rejected: an order whose
practices LabWin does not recognise cannot be loaded correctly, and that is a real
finding, not noise. The problem was never the severity, it was running the check
against tables we could not read.

**Comparing order contents before reusing a protocol on retry.** Attractive and
strictly better than the date window, but it needs a read shape (practices per
protocol) we have not exercised, and the retry path is the narrow case. Worth
revisiting if duplicates appear.
