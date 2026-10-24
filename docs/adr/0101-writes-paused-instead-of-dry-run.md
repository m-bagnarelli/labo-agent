# ADR 0101 — The write is decided per laboratory; `DRY_RUN` becomes an explicit brake

**Date:** 2026-10-24 · **Status:** accepted (implemented)
**Amends:** ADR 0018 (report-only gates and the `DRY_RUN` switch) · **Amended by:** ADR 0100 introduced the
per-tenant `has_labwin_api` this builds on · **Does not change:** which tables the gates read, the preingreso path

## Context

`DRY_RUN` did three things at once: it suppressed every external write, it turned the pre-write gates from blocking
into report-only, and once ADR 0100 landed it also decided which closing the patient received. Asked whether it was
still needed, the answer came back no:

- **Staging** writes to `mock_labwin`, never to a laboratory's LabWin; it already runs with writes enabled.
- **A laboratory without the API module** is `has_labwin_api: false` (ADR 0100): nothing is written, by configuration.
- **Production with the API** never wants writes suppressed.
- **Local** development points at the mock on `localhost:8078` (`tenants.example.json`).

So the flag had no legitimate position, and it had two bad ones. It was a second spelling of the same rule
(`has_labwin_api and not dry_run`), which can drift. And it could reach a state that lied by accident: `DRY_RUN=true`
on a laboratory **with** the API told the patient «recepción lo termina de cargar» in a laboratory whose reception
has no such flow — true about the write, false about the world. That is the smaller sibling of the audit's CRITICAL
#1, which ADR 0100 fixed.

## Decision

1. **`DRY_RUN` is gone.** `Settings.dry_run`, `gates_report_only` and the `dry_run` parameter of
   `DeskEngine.process_write` are removed, so the code has no ambient switch that changes patient-visible behaviour.

2. **The write is decided by one expression.** `Tenant.will_write(paused)` is `has_labwin_api and not paused`;
   nothing else decides whether a `POST /Pacientes` goes out.

3. **The brake is explicit and fast.** Two environment variables, no deploy and no `tenants*.json` edit to change:
   - `WRITES_PAUSED=true` pauses every laboratory;
   - `WRITES_PAUSED_TENANTS=slug1,slug2` pauses the named ones.
   `Settings.writes_paused_for(slug)` answers for one laboratory. A field in `tenants*.json` was rejected: it is
   auditable through git, but a brake that needs a commit and a deploy is not a brake.

4. **A paused write is not a failure, and the patient is told the truth.** The order is still validated and prepared;
   the case ends in `DERIVADO_HUMANO` (`derive_to_human`, AGENTS.md principle 3) and the patient is told a person will
   take over. Never the preingreso copy (that laboratory's reception does not expect a manual load) and never «quedó
   registrada». The `labwin_writes` row records status `paused`.

5. **The gates always block.** With `gates_report_only` gone, a critical finding or tables that cannot be read always
   derive (principle 2: if something does not validate, derive — never a doubtful write).

## Consequences

- One reason to not write, in one place, per laboratory, plus one brake that cannot be confused with a normal state.
- The «API laboratory under `DRY_RUN`» state is unreachable, so its misleading closing is gone.
- Losing `DRY_RUN` costs the appearance of an emergency stop, not the substance: the brake does that job, and does it
  without touching validation or the patient's copy.
- A deployment that still sets `DRY_RUN` is harmless: `Settings` ignores unknown variables — but the variable should be
  removed from Railway so nobody believes it still works.
