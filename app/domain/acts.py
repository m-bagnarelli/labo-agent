"""Dialogue acts: what the desk decided to *do* this turn.

Phase 4 of the mostrador redesign. `decide()` (app/services/turn.py) returns a
list of these; `render()` (app/services/render.py) turns them into the WhatsApp
sentence. The model never picks an act — a `TurnProposal` is data, and the
acts below are the closed set of things code is allowed to do with it.

Kept small on purpose. Each member exists because today's `_decide` (Phase 2)
already does that thing; new members are added only when a current outcome
cannot be expressed with the ones already here. The request-table
`ALLOWED_ACTS` gate (Phase 5) is what will freeze this set against the FSM.
"""

from typing import Any, Literal

from pydantic import BaseModel, Field


class AnswerFaq(BaseModel):
    """Answer a question (hours, coverage, prep) or small talk.

    `payload` is facts the renderer may quote — sede hours, a coverage-sheet
    row's `conditions_text`, a preparation note. The model, when it writes the
    wrapping sentence, is given this payload; it does not look the facts up.
    """

    kind: Literal["hours", "coverage", "prep", "small_talk", "deviation", "out_of_scope"]
    payload: dict[str, Any] = Field(default_factory=dict)


class AskSlot(BaseModel):
    """Ask for one missing thing, openly or as a yes/no on an inference.

    `retry` is the same question after an unusable answer, with the "no me
    quedó claro" wording; it is still this act, not a new one. Extra fields
    (`inferred_label`, `candidates`, `sede_names`) are what the templates
    interpolate — never patient identity beyond a DNI's last four.
    """

    slot: Literal["sede", "dni", "coverage", "correction", "photo"]
    mode: Literal["open", "confirm_inferred"] = "open"
    retry: bool = False
    inferred_label: str | None = None
    dni_last4: str | None = None
    candidates: list[str] = Field(default_factory=list)
    insurer_as_written: str | None = None
    sede_names: str | None = None


class ConfirmList(BaseModel):
    """The write confirmation: practices + sede + partial DNI (ADR 0025, amended).

    Name, doctor stamp and diagnosis are not fields, so they cannot leak onto
    the message. `unread_count` is renglones the vision pass would not name
    (they are confirmed at the mostrador, not on this list). `note` is an
    optional prefix ("Listo, te anoto en Quilmes.") when the confirmation is
    re-shown after a correction in the same turn.
    """

    practices: list[str] = Field(default_factory=list)
    sede: str = ""
    dni_last4: str = ""
    unread_count: int = 0
    unclear: bool = False
    note: str | None = None


class InvitePhoto(BaseModel):
    """Invite the patient to photograph a medical order they said they have."""


class AckPhoto(BaseModel):
    """Acknowledge a photo and say the order is being read."""


class Waiting(BaseModel):
    """Work is already in flight; acknowledge and stay put."""

    kind: Literal["extracting", "writing"]


class Handoff(BaseModel):
    """Pass the conversation to a person, with the paper attached.

    `reason` is the durable code-side cause (logged, shown to the operator).
    `template` selects the patient-facing sentence; `None` is the generic
    derivation sentence. `dossier` is what we already know — for the operator,
    never interpolated into the WhatsApp copy.
    """

    reason: str
    dossier: dict[str, Any] = Field(default_factory=dict)
    template: str | None = None
    mention: str | None = None


class Refuse(BaseModel):
    """Decline without deriving: injection, unsupported type, off-topic."""

    kind: Literal["injection", "unsupported", "image_unprocessed", "out_of_scope"]


class Closing(BaseModel):
    """The alta is done (or prepared, when nothing was written): sede, coverage, prep."""

    sede_name: str
    protocol: str | None = None
    coverage_name: str | None = None
    conditions_text: str | None = None
    requires_authorization: bool = False
    order_validity_days: int | None = None
    preparation: str | None = None
    opening_hours: str | None = None


DialogueAct = (
    AnswerFaq
    | AskSlot
    | ConfirmList
    | InvitePhoto
    | AckPhoto
    | Waiting
    | Handoff
    | Refuse
    | Closing
)
