"""`TodayDecideBrain`: the replay `Brain` wrapping `InboundService._decide`.

Phase 4 (ADR 0033) moved the policy into `app.services.turn.decide`; inbound's
`_decide` / `_route_extraction` are now the I/O wrapper around it. This
module still reaches those private methods — that is the adapter — so a
replay turn runs the same interpret → capture → decide → render path
`handle()` does, with every side effect stubbed.

`app/services/inbound.py` *is* modified in Phase 4; the reach into private
methods stays because replay must not go through `handle()` (no Tx1/Tx2, no
outbox, no Jev).

`_maybe_interpret_turn` (ADR 0030) is called explicitly, once per text turn,
before `_decide` — mirroring exactly how `handle()` sequences the two — so
the `TurnProposal` it returns reaches `_decide`'s `proposal` parameter the
same way it does in production. `_maybe_interpret_turn` already skips
non-text turns, `IN_FLIGHT_STATES`, and injection attempts on its own;
nothing here duplicates that.

`_capture_turn` (ADR 0032) sits between the two, for the same reason and in
the same order: the scratchpad it writes reaches `_decide` through `context`,
and rides back out on the decision's `context_updates` so the engine carries
it to the next turn. Without this the replay would run Phase 2's code with an
empty paper on every turn and report that nothing changed — the one failure
mode a verification tool must not have.

Two things make that reach safe:

1. Every side effect `_decide`'s reachable code performs is constructor-
   injected on `InboundService` already (`llm`, `knowledge`, `patient_lookup`,
   `gates_reader`, `write_order`, `extraction`, `jev`) — this module supplies
   stubs/fixtures for all of them, in `build_inbound_service` below. No
   change to `inbound.py` was needed to make it replay-safe. `jev` (the
   TypeSafe/Jev shadow classifier, ADR 0029) is left `None` explicitly: its
   only call site is `handle()`'s `_schedule_jev_shadow`, scheduled *after*
   `_decide` returns, and replay never calls `handle()` — but `None` is
   passed anyway, on purpose, rather than relying on that call graph never
   changing. TypeSafe must never see a single byte of a replayed
   conversation, staging or fixture.
2. Two methods are not injectable — `_latest_extraction` and
   `_latest_order_id` read `self._sessionmaker` directly (they exist to read
   back an order row written earlier in the same real conversation). This
   harness never has a real order row, so both are shadowed on the
   *instance* (`service._latest_extraction = store.latest_extraction`) to
   read from `ReplayOrderStore` — an in-memory dict this module owns — instead.
   `_ForbiddenSessionmaker` is wired in as `sessionmaker` so that any other
   path into the database this analysis missed fails loudly instead of
   quietly hitting Postgres.

`_route_extraction` is called directly (never through
`process_order_extraction`, the outbox worker's entry point) because that
entry point re-runs Sonnet vision, which replay must not do (see
`llm_stub.py`'s module docstring). The extraction is read from the order row
(DB mode) or the fixture's `stub_extraction` (fixture mode) — see
`models.ReplayTurn.order_extraction` — and fed straight to `_route_extraction`,
which is pure routing over an already-decided extraction.
"""

from __future__ import annotations

import uuid
from dataclasses import replace

from app.domain.conversation import ConversationState
from app.domain.order import OrderExtraction
from app.domain.tenant import Tenant as TenantConfig
from app.providers.whatsapp import InboundMessage
from app.services.gates import GateTables
from app.services.inbound import InboundService, _Decision

from .models import Decision, ReplayTurn, Snapshot


class _ForbiddenSessionmaker:
    """`InboundService.sessionmaker` for replay. Never legitimately called —
    see the module docstring. Raising here turns a missed side-effect path
    into a loud crash instead of a silent read (or, worse, a silent write)
    against whatever database happens to be configured."""

    def __call__(self):
        raise RuntimeError(
            "replay: InboundService attempted to open a live DB session; "
            "only ReplayOrderStore-backed reads are permitted during _decide "
            "(see brain_today.py)"
        )


async def _forbidden_write_order(*_args, **_kwargs):
    raise RuntimeError(
        "replay: write_order was invoked; this can only happen from "
        "process_labwin_create, which replay never calls"
    )


async def _fixture_gates(_tenant_slug: str) -> GateTables:
    """Nomen + ObraSoc rows the fixtures need. Replay never hits LabWin.

    Includes ADN (fixture 2, sin-orden) plus the photo-path practices so
    wiring the reader does not turn a happy-path extraction into a gate
    failure. PARTICULAR and OSDE 69 cover the two write kinds.
    """
    return GateTables(
        nomen=[
            {"Nombre": "ADN", "Abrev": "ADN", "Codigo": "9001"},
            {"Nombre": "Glucemia", "Abrev": "GLU", "Codigo": "1010"},
            {"Nombre": "Hemograma", "Abrev": "HEM", "Codigo": "1001"},
        ],
        obrasoc=[
            {"Nombre": "PARTICULAR", "Numero": "999"},
            {"Nombre": "OSDE", "Numero": "69"},
        ],
        medicos=[],
    )


class ReplayOrderStore:
    """In-memory stand-in for the one thing `_decide`'s reachable code reads
    back from Postgres: the most recent order's raw extraction for this
    conversation. Populated when an "extraction_outcome" turn runs; read by
    the shadowed `_latest_extraction` / `_latest_order_id`.

    `order_id` is a fresh UUID per record — nothing ever persists it, it only
    has to be non-None so `decide()` treats a "sí" on READY as
    resolvable instead of deriving on "no stored order to write".
    """

    def __init__(self):
        self._extractions: dict[str, OrderExtraction] = {}
        self._order_ids: dict[str, uuid.UUID] = {}

    def record(self, conversation_id: str, extraction: OrderExtraction) -> None:
        self._extractions[conversation_id] = extraction
        self._order_ids[conversation_id] = uuid.uuid4()

    async def latest_extraction(self, conversation_id) -> OrderExtraction | None:
        return self._extractions.get(str(conversation_id))

    async def latest_order_id(self, conversation_id) -> uuid.UUID | None:
        return self._order_ids.get(str(conversation_id))


def build_inbound_service(
    tenant: TenantConfig, knowledge, llm
) -> tuple[InboundService, ReplayOrderStore]:
    """One `InboundService` wired for offline replay: real coverage
    matching, real gates *skip* (no reader wired — see ADR, "gates and
    knowledge are stubbed"), real staged flow, zero I/O beyond `knowledge`
    and `llm`, both already side-effect-free by construction."""
    service = InboundService(
        sessionmaker=_ForbiddenSessionmaker(),
        llm=llm,
        knowledge=knowledge,
        tenants_by_slug={tenant.id: tenant},
        extraction=object(),  # only ever truthiness-checked by _decide's image branch
        patient_lookup=lambda tenant_slug, sede_id, dni: "unavailable",
        gates_reader=_fixture_gates,
        write_order=_forbidden_write_order,
        reset_command_enabled=False,
        gates_report_only=False,
        # ADR 0029: the Jev/TypeSafe shadow classifier. `handle()` is the
        # only caller (never `_decide`, which is all this harness invokes),
        # so this is a defensive statement of intent as much as a functional
        # one — see the module docstring. Never wire a TypeSafeProvider here.
        jev=None,
    )
    store = ReplayOrderStore()
    service._latest_extraction = store.latest_extraction  # type: ignore[method-assign]
    service._latest_order_id = store.latest_order_id  # type: ignore[method-assign]
    return service, store


def _to_decision(raw: _Decision) -> Decision:
    return Decision(
        reply_body=raw.reply_body,
        target_state=raw.target_state.value if raw.target_state is not None else None,
        context_updates=dict(raw.context_updates),
        derive=raw.derive,
        reason=raw.reason,
        effects=tuple(item_type for item_type, _payload in raw.outbox_items),
    )


class TodayDecideBrain:
    """The Phase 3 `Brain`. See the module docstring for what makes reaching
    into `InboundService`'s private methods safe here."""

    def __init__(self, service: InboundService, order_store: ReplayOrderStore):
        self._service = service
        self._order_store = order_store

    async def decide(self, turn: ReplayTurn, snapshot: Snapshot) -> Decision:
        # `InboundService`'s private methods type-hint `conversation_id` as
        # `uuid.UUID`, but nothing on this path calls a UUID-only method on
        # it (it is only ever `str()`-ed or used as a dict key — see
        # `ReplayOrderStore`) — Python does not enforce the hint, and a
        # fixture's conversation id ("fixture-conv1-...") is not a real UUID.
        # Passed through as-is rather than coerced.
        conversation_id = snapshot.conversation_id
        context = dict(snapshot.context)
        if self._service._llm is not None:
            # `StubLLM` keys its cache lookup off this attribute (llm_stub.py);
            # a real `LLMProvider` (--llm live) has no use for it and setting
            # it is a harmless no-op on any plain Python object.
            self._service._llm.current_wa_message_id = turn.wa_message_id

        if turn.type == "extraction_outcome":
            if turn.order_extraction is None:
                return Decision(
                    reply_body=None,
                    derive=True,
                    reason="replay: no extraction data recovered for this photo",
                )
            extraction = OrderExtraction.model_validate(turn.order_extraction)
            self._order_store.record(snapshot.conversation_id, extraction)
            match = await self._service._match_extracted_insurer(extraction)
            raw = await self._service._route_extraction(
                extraction, match, context, snapshot.tenant_slug, conversation_id
            )
            return _to_decision(raw)

        message = InboundMessage(
            wa_message_id=turn.wa_message_id,
            from_phone="",  # not read by _decide; identity travels via conversation_id
            phone_number_id="",  # idem
            type=turn.type,
            text=turn.text,
            media_id=turn.media_id,
        )
        state = ConversationState(snapshot.state)
        # ADR 0030: one structured read of the turn before _decide routes it.
        # `_maybe_interpret_turn` already skips non-text turns, in-flight
        # states and injection attempts on its own — reused as-is rather than
        # duplicated here.
        proposal = await self._service._maybe_interpret_turn(
            message, state, snapshot.history, snapshot.tenant_slug, conversation_id
        )
        # ADR 0032, in handle()'s order: capture, then decide over the context
        # the capture produced.
        capture = await self._service._capture_turn(
            message, state, context, proposal, snapshot.tenant_slug, conversation_id
        )
        context.update(capture.context_updates)
        raw = await self._service._decide(
            message,
            state,
            snapshot.history,
            context,
            snapshot.tenant_slug,
            conversation_id,
            proposal,
            capture,
        )
        decision = _to_decision(raw)
        if capture.context_updates:
            decision = replace(
                decision,
                context_updates={**capture.context_updates, **decision.context_updates},
            )
        return decision
