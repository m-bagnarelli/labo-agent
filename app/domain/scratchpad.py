"""The scratchpad: what the patient has already told us, before there is a
request to write it on.

Phase 2 of the mostrador redesign. A desk clerk writes on a piece of paper as
the patient talks — the branch they mentioned on the way in, the document they
read out while looking for the order — and never asks for any of it twice.
Until the request table exists (Phase 5) that paper is this model, persisted
as `conversations.context["scratchpad"]`.

Each fact carries three things and not one more:

- `value`   — already validated by `app/services/validators.py`. A sede id,
              not a sede mention; digits that passed the DNI rules, not the
              number the patient typed.
- `source`  — `stated` (they said it, or answered the question), `inferred`
              (it showed up inside a question of theirs: "¿hasta qué hora en
              Wilde?"), `from_order` (the vision read it off the photo).
- `at`      — when it was recorded, so an operator reading the dossier can
              tell an answer from a leftover.

`source` is the whole point. Something `stated` is filled in and the question
is skipped; something `inferred` is filled in and confirmed with a yes/no,
because asking about hours in Wilde is not the same as choosing Wilde. What a
source may overwrite is decided here, once, by `_outranks`, rather than by
whichever branch happens to be writing.

Versioned (`v1`) because this JSON outlives a deploy: a conversation mid-flow
when the shape changes must degrade to an empty scratchpad — one question
re-asked — never to a crash or to a fact read as something it is not.
"""

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

import structlog
from pydantic import BaseModel, Field, ValidationError

log = structlog.get_logger(__name__)

# Key under `conversations.context`. Documented in docs/database.md.
SCRATCHPAD_KEY = "scratchpad"
SCRATCHPAD_VERSION = 1


class FactSource(StrEnum):
    """Where a fact came from, which is what decides whether it is trusted
    enough to skip a question."""

    STATED = "stated"
    INFERRED = "inferred"
    FROM_ORDER = "from_order"


class Fact(BaseModel):
    """One remembered fact. `value` is deliberately untyped at this level:
    the accessors below narrow it, and a JSON blob written by an older deploy
    must be readable rather than fatal."""

    value: Any
    source: FactSource
    at: datetime = Field(default_factory=lambda: datetime.now(UTC))


# Fields the medical order is authoritative about, so a reading of the photo
# outranks anything said in chat (approved decision, propuesta §3.5): the order
# is what the patient is entitled to have done, and "solo la glucemia" is a
# conversation for the mostrador, not an edit to the alta. Everywhere else the
# chat wins — the typed DNI beats handwriting OCR, and how they pay today beats
# whoever signed the paper.
ORDER_AUTHORITATIVE_FIELDS = frozenset({"practices"})

FIELDS = ("sede", "dni", "insurer", "has_order", "particular", "practices")


def _rank(field: str, source: FactSource) -> int:
    """How much authority `source` has over `field`. Higher wins."""
    if field in ORDER_AUTHORITATIVE_FIELDS:
        return {FactSource.INFERRED: 0, FactSource.STATED: 1, FactSource.FROM_ORDER: 2}[source]
    return {FactSource.INFERRED: 0, FactSource.FROM_ORDER: 1, FactSource.STATED: 2}[source]


def _outranks(field: str, new: FactSource, old: FactSource) -> bool:
    """Whether a new fact may overwrite the one already on the paper.

    Equal sources overwrite: the patient restating their sede is the patient
    changing their mind, and the later statement is the one that counts. A
    weaker source never does — an `inferred` sede must not erase one the
    patient actually chose.
    """
    return _rank(field, new) >= _rank(field, old)


class Scratchpad(BaseModel):
    """Facts gathered before (and alongside) the request. All optional: an
    empty scratchpad is the normal state of a new conversation."""

    version: Literal[1] = SCRATCHPAD_VERSION
    sede: Fact | None = None  # value: sede id, resolved against the tenant
    dni: Fact | None = None  # value: 7–8 digits, validated
    insurer: Fact | None = None  # value: coverage-sheet entry name, verbatim
    has_order: Fact | None = None  # value: bool
    particular: Fact | None = None  # value: bool
    practices: Fact | None = None  # value: list[str], as the patient wrote them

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
        """Write one fact, honouring precedence. Returns whether it was taken.

        `correction=True` is the patient saying "no, mejor en Quilmes": it
        overwrites whatever is there, from any source. That is the one way a
        weaker source replaces a stronger one, and it is explicit by
        construction — the interpreter only sets it when the turn corrects
        something.
        """
        if field not in FIELDS:  # pragma: no cover - programming error
            raise ValueError(f"unknown scratchpad field {field!r}")
        if value is None:
            return False
        current = self.get(field)
        if current is not None and not correction and not _outranks(field, source, current.source):
            return False
        setattr(self, field, Fact(value=value, source=source, at=at or datetime.now(UTC)))
        return True

    def forget(self, field: str) -> None:
        """Drop a fact the patient just rejected ("no", to a confirmation).

        Without this the next pass through the chain would offer the same
        inference again, which is the re-asking this whole model exists to
        stop, only worse: the patient already said no to it.
        """
        if field not in FIELDS:  # pragma: no cover - programming error
            raise ValueError(f"unknown scratchpad field {field!r}")
        setattr(self, field, None)

    def value_of(self, field: str, *sources: FactSource) -> Any:
        """The value of `field` when it came from one of `sources`, else None.

        The callers read as the rule they implement: `value_of("dni",
        FactSource.STATED)` is "the DNI the patient typed", which is the one
        that beats the photo.
        """
        fact = self.get(field)
        if fact is None:
            return None
        if sources and fact.source not in sources:
            return None
        return fact.value

    def as_context(self) -> dict:
        """The `context["scratchpad"]` value: JSON-safe, no None branches."""
        return self.model_dump(mode="json", exclude_none=True)


def load_scratchpad(context: dict | None) -> Scratchpad:
    """Read the scratchpad out of a conversation context.

    Never raises. A blob written by a different version, or corrupted by hand
    in the panel, comes back empty and is logged: the cost is a question asked
    again, which is exactly what happened before this existed.
    """
    raw = (context or {}).get(SCRATCHPAD_KEY)
    if not raw:
        return Scratchpad()
    try:
        return Scratchpad.model_validate(raw)
    except ValidationError as exc:
        log.warning("scratchpad.unreadable", error=str(exc))
        return Scratchpad()


def masked_fields(scratchpad: Scratchpad) -> dict:
    """A structlog-safe view: which fields are held and where each came from,
    never the values. Same PHI rule as `TurnProposal.masked_fields` — a DNI
    must not reach the logs through the object designed to remember it."""
    return {
        field: fact.source.value for field in FIELDS if (fact := scratchpad.get(field)) is not None
    }
