"""The replay harness's own data shapes and the `Brain` seam.

Phase 3 shipped `TodayDecideBrain` wrapping `InboundService._decide`. Phase
4's `decide()` (`app/services/turn.py`) is reached through that same inbound
path (`DecideBrain` in `brain_decide.py` is the adapter). Phase 5 replaces
the policy again once `requests` exists. None of that should touch
`engine.py`, `report.py` or the fixture/DB loaders — only a new `Brain`
implementation is needed.

`ReplayTurn` and `Snapshot` are a deliberately narrow subset of what the real
pipeline carries: exactly what a decision needs to be recomputed offline,
with no session, no lock, no outbox. `Decision` is the matching narrow
subset of what a decision produces — enough to render a reply, move the
simulated FSM, and diff context, plus the outbox *types* the brain would
have enqueued (`effects`) so a Phase 5 write can be asserted without a
real LabWin POST.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

# Recognized by both fixture and DB turn sources. "extraction_outcome" is
# synthetic: it never arrives over WhatsApp, it stands in for the durable
# `order_extract` outbox item's outcome (ADR 0011), which today's `_decide`
# does not itself compute (see brain_today.py for why the split exists).
# "take_control" / "return_control" are panel actions (ADR 0035): they never
# go through `decide()`; the engine applies `handoff` the same way the admin
# endpoints do.
TurnType = str  # "text" | "image" | "extraction_outcome" | "take_control" | "return_control"


@dataclass(frozen=True)
class ReplayTurn:
    """One step of a reconstructed conversation.

    `wa_message_id` is only used to key `old_reply` lookups and stays out of
    any patient-facing output. `order_extraction` carries the vision output
    for an "extraction_outcome" turn (or None when it could not be
    recovered — see `db_source.py`); it is always raw dict data (validated
    into `OrderExtraction` by the brain, never by the loader).
    """

    type: TurnType
    text: str | None = None
    media_id: str | None = None
    wa_message_id: str = ""
    order_extraction: dict | None = None


@dataclass(frozen=True)
class Snapshot:
    """Everything a decision is made from. No session, no lock: the harness
    owns this state in memory for the whole replay of one conversation."""

    state: str
    context: dict
    history: list[dict]
    tenant_slug: str
    conversation_id: str


@dataclass(frozen=True)
class OldReply:
    """The ground-truth reply for one turn, from whichever source loaded it
    (a real outbound message in DB mode, an authored constant or `null` in
    fixture mode). `note` explains a `None` text — almost always "this was
    LLM prose and --llm off cannot reproduce it" — so the report never prints
    a blank cell without saying why."""

    text: str | None
    note: str | None = None


@dataclass(frozen=True)
class Decision:
    """What a `Brain` proposes for one turn — a structural subset of
    `app.services.inbound._Decision`, independent of which pipeline produced
    it. `outbox_items` are never enqueued and are not part of this shape on
    purpose: a replay that could enqueue real work would not be a replay."""

    reply_body: str | None
    target_state: str | None = None
    context_updates: dict = field(default_factory=dict)
    derive: bool = False
    reason: str = ""
    # Outbox types the production path would enqueue (`order_extract`,
    # `labwin_create_order`). Never executed here; listed so a replay can
    # assert a write was decided.
    effects: tuple[str, ...] = ()


@runtime_checkable
class Brain(Protocol):
    """The seam Phase 4/5 swap in for a new decision pipeline.

    Implement this once against `decide()` (Phase 4) or the `requests`-backed
    policy (Phase 5), pass it to `engine.replay_conversation` in place of
    `TodayDecideBrain`, and the rest of the tool — turn reconstruction,
    redaction, Markdown/CSV, summary counts — needs no change.
    """

    async def decide(self, turn: ReplayTurn, snapshot: Snapshot) -> Decision: ...
