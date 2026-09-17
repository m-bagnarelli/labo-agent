# ADR 0017 — Transitions fail closed, and the router is checked against the FSM at boot

Date: 2026-08-12
Status: accepted

## Context

`InboundService` decides what to do with a message and hands `_apply_decision` a
`_Decision` carrying a `target_state` and a reply. `_apply_decision` validated the move
against `VALID_TRANSITIONS` (app/domain/conversation.py) and, when the FSM did not declare
the edge, logged a warning, **skipped the state change, and enqueued the reply anyway**:

```python
else:  # pragma: no cover - all current routes are valid
    logger.warning("inbound.invalid_transition", ...)
```

The comment was false. An audit enumerated the 24 `(state a decision is applied in →
target)` routes the router can emit and evaluated each against the table: **seven were
rejected**, including the main happy path.

A photo whose order names an insurer that matches the coverage sheet settles the coverage
inside the extraction outcome and asks the next missing thing straight away. That decision
is applied while the conversation is still in `EXTRAYENDO`, and `EXTRAYENDO →
CONFIRMACION_PACIENTE` was not declared. So the patient was asked "¿En qué sede te
atendés?" while the conversation stayed in `EXTRAYENDO` — and their answer, text arriving
in a state the text router does not handle, derived them to a human.

The full set:

| From | To | Route |
|---|---|---|
| `EXTRAYENDO` | `CONFIRMACION_PACIENTE` | extraction outcome asks for the sede |
| `EXTRAYENDO` | `PIDIENDO_DATOS` | extraction outcome asks for the DNI |
| `PIDIENDO_DATOS` | `EXTRAYENDO` | a new photo arrives mid-flow |
| `CONFIRMACION_PACIENTE` | `EXTRAYENDO` | idem |
| `CARGANDO_LABWIN` | `EXTRAYENDO` | idem |
| `CONFIRMADA` | `EXTRAYENDO` | the returning patient's second order |
| `PIDIENDO_DATOS` | `CONSULTA_GENERAL` | the F2 read-only closing |

`git show` confirms the table and the routes have been identical since F2 (only ruff
reformatted them), so this predates the durable pipeline; `tests/test_order_flow.py`
asserts a state the code cannot produce, and CI runs ruff only, so nothing caught it.

Two separate faults: the table was missing edges, and a rejection was survivable.

## Decision

**1. Transitions fail closed.** A target the FSM does not declare reachable derives the
conversation to a human. The decision's reply and its outbox items are dropped.

The reasoning is that a rejected transition is a bug, not a state change to skip. Acting on
half a decision — replying without moving — breaks the coupling between the question asked
and the state that will route the answer, which is the whole basis of the design. Deriving
keeps the patient answered (AGENTS.md principle 3) and puts the case in front of an operator
instead of corrupting the conversation in silence. Dropping the outbox items matters too:
enqueuing the extraction pipeline for a decision we just refused would burn a vision call
whose outcome a derived conversation discards.

**2. The missing edges are declared.** `EXTRAYENDO` reaches `CONFIRMACION_PACIENTE` and
`PIDIENDO_DATOS`; `PIDIENDO_DATOS` reaches `CONSULTA_GENERAL`; and `EXTRAYENDO` is now
reachable from every state that can still receive a photo — a new photo always supersedes
whatever the flow was doing, including a `CONFIRMADA` conversation coming back with a
second order.

**3. The router declares its routes, and boot checks them.** `ROUTER_ROUTES` in
`app/services/inbound.py` lists every `(sources → targets)` the router can emit, next to
the router itself. `assert_router_edges_are_declared()` validates all of them against
`VALID_TRANSITIONS` and is called from `create_app`, so a mismatch fails the deploy.

## Consequences

- A failed deploy is now a possible outcome of adding a `target_state` without declaring
  its route. That is the intent: loud at deploy beats silent in a conversation. Verified
  against the pre-fix table, the gate reports exactly the seven routes above.
- `ROUTER_ROUTES` is a third artifact that can drift from the router it describes — but it
  drifts *loudly*, which the previous arrangement did not. Deriving the table from the
  emitters (each `_Decision` declaring its own edge) would remove the duplication
  entirely and is the better end state; it is a larger refactor of `_Decision` and was not
  taken now.
- The F4 payment states (`ESPERANDO_PAGO`, `PAGO_CONFIRMADO`) are excluded from the source
  sets rather than given speculative edges. Wiring payments means revisiting `ROUTER_ROUTES`.
- `_apply_decision` returns `False` on a blocked transition, joining "an operator took
  over" under the same meaning: the reply was discarded.

## Alternatives considered

**Log and keep replying (the status quo).** Rejected: it is what let two phases pass with a
broken happy path.

**Force the transition, ignoring the table.** Rejected: it makes `VALID_TRANSITIONS`
decorative, and the FSM is the mechanism that stops the LLM from steering state
(AGENTS.md principle 1).

**Migrate to a graph framework (LangGraph), where an undeclared edge cannot be expressed.**
Genuinely the strongest structural argument for a framework, and it was reopened during the
audit. Rejected for now: the durability primitives (advisory lock, `FOR UPDATE SKIP LOCKED`,
the two-transaction split of ADR 0005, idempotency on `wa_message_id`) are ours and correct,
a checkpointer fits an *execution* rather than a message arriving days later, and the state
it would own is the same state `/admin/*` and the operator panel read. The boot gate buys the
one property the framework offered here.
