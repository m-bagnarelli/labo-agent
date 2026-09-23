"""The request form: the durable paper for one study intake.

Phase 5 of the mostrador redesign. Conversation state is the request's
status (plus the human and reserved payment states). Slots remember both
the value and where it came from, so a fact said before the request opened
(the scratchpad) copies across without being asked again.

Pure domain: no I/O. Persistence is `app.repositories.requests`.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field, ValidationError

from app.domain.conversation import ConversationState
from app.domain.scratchpad import FIELDS, Fact, FactSource, Scratchpad

# Key under conversations.context used only as a replay/in-memory carry of the
# current snapshot. Production persistence is the `requests` table; inbound
# writes both so a turn that has not yet committed still sees its own merge.
REQUEST_CONTEXT_KEY = "_request"


class RequestKind(StrEnum):
    ORDER_PHOTO = "order_photo"
    ESTUDIO_SIN_ORDEN = "estudio_sin_orden"


class RequestStatus(StrEnum):
    NONE = "NONE"
    COLLECTING = "COLLECTING"
    EXTRACTING = "EXTRACTING"
    READY = "READY"
    WRITING = "WRITING"
    DONE = "DONE"
    HUMAN = "HUMAN"


class ConfirmStatus(StrEnum):
    PENDING = "pending"
    YES = "yes"
    NO = "no"


# Intake still in flight. `handoff.return_control` resumes these instead of
# dropping the conversation into general chat (ADR 0035). HUMAN / NONE are
# closed papers; DONE is a finished alta.
OPEN_REQUEST_STATUSES = frozenset(
    {
        RequestStatus.COLLECTING,
        RequestStatus.EXTRACTING,
        RequestStatus.READY,
        RequestStatus.WRITING,
    }
)


def resume_conversation_state(form: RequestForm | None) -> ConversationState:
    """Where the agent continues after an operator returns the thread.

    Open intake statuses map 1:1 onto conversation state so the next
    `decide()` re-issues `AskSlot` / `ConfirmList` / `Waiting` instead of
    treating the turn as a cold start. A DONE request (the alta already
    landed) stays DONE. HUMAN, NONE, or a missing paper go to INICIO — a
    derive does not auto-resume without a new operator action that leaves
    the request open.
    """
    if form is None:
        return ConversationState.INICIO
    if form.status in OPEN_REQUEST_STATUSES:
        return ConversationState(form.status.value)
    if form.status == RequestStatus.DONE:
        return ConversationState.DONE
    return ConversationState.INICIO


# Scratchpad field → request slot. `sede` is stored as the resolved sede id.
_SCRATCHPAD_TO_SLOT = {
    "sede": "sede_id",
    "dni": "dni",
    "insurer": "coverage",
    "particular": "particular",
    "practices": "practices",
    "has_order": "has_order",
}

SLOT_FIELDS = ("practices", "coverage", "particular", "sede_id", "dni", "has_order")


class RequestSlots(BaseModel):
    """What we know about this request. Each field is a `Fact` or absent."""

    practices: Fact | None = None
    coverage: Fact | None = None
    particular: Fact | None = None
    sede_id: Fact | None = None
    dni: Fact | None = None
    has_order: Fact | None = None

    def get(self, field: str) -> Fact | None:
        return getattr(self, field, None)

    def record(
        self,
        field: str,
        value: Any,
        source: FactSource,
        *,
        correction: bool = False,
        at: datetime | None = None,
    ) -> bool:
        if field not in SLOT_FIELDS:
            raise ValueError(f"unknown request slot {field!r}")
        if value is None:
            return False
        current = self.get(field)
        if current is not None and not correction and not _outranks(field, source, current.source):
            return False
        setattr(self, field, Fact(value=value, source=source, at=at or datetime.now(UTC)))
        return True

    def forget(self, field: str) -> None:
        if field not in SLOT_FIELDS:
            raise ValueError(f"unknown request slot {field!r}")
        setattr(self, field, None)

    def value_of(self, field: str, *sources: FactSource) -> Any:
        fact = self.get(field)
        if fact is None:
            return None
        if sources and fact.source not in sources:
            return None
        return fact.value


def _rank(field: str, source: FactSource) -> int:
    # Practices: the order wins (photo path). Everywhere else the typed chat
    # beats OCR, matching the scratchpad rule (ADR 0032).
    if field == "practices":
        return {FactSource.INFERRED: 0, FactSource.STATED: 1, FactSource.FROM_ORDER: 2}[source]
    return {FactSource.INFERRED: 0, FactSource.FROM_ORDER: 1, FactSource.STATED: 2}[source]


def _outranks(field: str, new: FactSource, old: FactSource) -> bool:
    return _rank(field, new) >= _rank(field, old)


class RequestForm(BaseModel):
    """One request, the shape `decide()` reads and writes."""

    id: UUID | None = None
    conversation_id: UUID | None = None
    tenant_id: UUID | None = None
    kind: RequestKind | None = None
    status: RequestStatus = RequestStatus.NONE
    slots: RequestSlots = Field(default_factory=RequestSlots)
    needed: list[str] = Field(default_factory=list)
    confirm: ConfirmStatus = ConfirmStatus.PENDING
    order_id: UUID | None = None

    def is_open(self) -> bool:
        return self.status not in {RequestStatus.NONE, RequestStatus.DONE, RequestStatus.HUMAN}

    def is_particular(self) -> bool:
        return self.slots.value_of("particular") is True

    def practices_list(self) -> list[str]:
        raw = self.slots.value_of("practices")
        if not raw:
            return []
        names: list[str] = []
        for item in raw:
            if isinstance(item, str) and item.strip():
                names.append(item.strip())
            elif isinstance(item, dict):
                name = item.get("name") or item.get("as_written")
                if name:
                    names.append(str(name).strip())
        return names

    def merge_scratchpad(self, scratchpad: Scratchpad, *, correction: bool = False) -> set[str]:
        """Copy scratchpad facts onto the form. Returns slots that changed."""
        changed: set[str] = set()
        for field in FIELDS:
            fact = scratchpad.get(field)
            if fact is None:
                continue
            slot = _SCRATCHPAD_TO_SLOT[field]
            if self.slots.record(slot, fact.value, fact.source, correction=correction, at=fact.at):
                changed.add(slot)
        return changed

    def compute_needed(self) -> list[str]:
        """What is still missing before a confirmation can be shown.

        Coverage *or* particular fills the insurer slot. Practices must be
        present; matching them against Nomen is the caller's job.
        """
        needed: list[str] = []
        if not self.practices_list():
            needed.append("practices")
        if (
            self.slots.value_of("particular") is not True
            and self.slots.value_of("coverage") is None
        ):
            needed.append("insurer")
        if self.slots.value_of("sede_id") is None:
            needed.append("sede")
        # Sin orden never writes LabWin, so a document number is not a slot
        # (ADR 0060). A volunteered DNI can still sit on the paper.
        if self.kind != RequestKind.ESTUDIO_SIN_ORDEN and self.slots.value_of("dni") is None:
            needed.append("dni")
        self.needed = needed
        return list(needed)

    def as_snapshot(self) -> dict:
        """JSON-safe dict for the `requests` row and for replay context."""
        return self.model_dump(mode="json")

    def dossier_view(self) -> dict:
        """Operator-facing view: status, kind, slots with sources, needed."""
        slots: dict[str, dict] = {}
        for field in SLOT_FIELDS:
            fact = self.slots.get(field)
            if fact is None:
                continue
            slots[field] = {
                "value": fact.value,
                "source": fact.source.value,
                "at": fact.at.isoformat() if fact.at else None,
            }
        return {
            "id": str(self.id) if self.id else None,
            "status": self.status.value,
            "kind": self.kind.value if self.kind else None,
            "slots": slots,
            "needed": list(self.needed),
            "confirm": self.confirm.value,
        }


def empty_request() -> RequestForm:
    return RequestForm()


def load_request(raw: dict | None) -> RequestForm:
    """Read a snapshot (context carry or repository dump). Never raises."""
    if not raw:
        return RequestForm()
    try:
        return RequestForm.model_validate(raw)
    except ValidationError:
        return RequestForm()


def request_from_scratchpad(
    scratchpad: Scratchpad,
    *,
    kind: RequestKind,
    status: RequestStatus = RequestStatus.COLLECTING,
) -> RequestForm:
    form = RequestForm(kind=kind, status=status)
    form.merge_scratchpad(scratchpad)
    form.compute_needed()
    return form
