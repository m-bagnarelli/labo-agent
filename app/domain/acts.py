"""Dialogue acts: what the desk decided to do this turn.

Phase 4 of the mostrador redesign. `decide()` (app/services/turn.py) is the
only producer; `render()` (app/services/render.py) is the only consumer that
turns an act into a patient-facing sentence. The model never picks an act
(AGENTS.md principle 1) — it may only phrase `AnswerFaq` prose after the
code has already chosen that act.

The catalog is closed on purpose. A new shape is added only when today's
router cannot be expressed without it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

# Slots the desk asks by name. `correction` is "sede or DNI?" after a
# declined confirmation, not a value of its own. `practices` is the
# sin-orden path (chat → Nomen).
Slot = Literal["sede", "dni", "insurer", "correction", "practices"]
AskMode = Literal["open", "confirm_inferred"]
FaqKind = Literal["hours", "coverage", "prep", "general"]
WaitingKind = Literal["extracting", "writing"]
RefuseKind = Literal["injection", "unsupported", "out_of_scope", "unprocessable_image"]
HandoffKind = Literal[
    "generic",
    "sin_orden",
    "unreadable_photo",
    "pipeline_failure",
    "particular",
    "dni_give_up",
    "sede_give_up",
    "candidate_unresolved",
    "gates_failed",
    "gates_unavailable",
    "insurer_unknown",
    "unmatched_practice",
    "correction_give_up",
    "confirm_declined",
    "write_failed",
]


@dataclass(frozen=True)
class AnswerFaq:
    """Answer a question. Structured kinds are rendered from `payload`
    (hours, a coverage quote, a preparation quote); `general` is small talk
    and is the only kind Haiku is allowed to phrase.

    Coverage `payload` shapes:
    - insurer-only: `{name}` — accept yes/no (ADR 0040); never `conditions_text`.
    - practice-scoped: `{scope: "practice", name, practice, verdict, excerpt?}`
      where `verdict` is `covered` or `conditioned`; `decide()` never emits
      this act for an uninterpretable sheet row (those go to `Handoff`).
    Hours `payload` shapes:
    - one sede: `{sede_name, hours}` — full inherited `opening_hours`.
    - all sedes: `{sedes: [{sede_name, hours}, ...]}`.
    - weekday filter (ADR 0042): `{weekday, sedes}` — only branches whose
      curated string includes that day; `hours` is the inherited window.
    """

    kind: FaqKind
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AskSlot:
    """Ask for one missing fact, or confirm one we only inferred.

    Extra fields exist so today's copy can be reproduced without new act
    types: a failed parse (`invalid`), the inferred label for a yes/no, the
    insurer shortlist, the tenant's sede names for the open question.
    """

    slot: Slot
    mode: AskMode = "open"
    invalid: bool = False
    inferred_label: str | None = None
    candidates: tuple[str, ...] = ()
    insurer_as_written: str | None = None
    sede_names: str | None = None


@dataclass(frozen=True)
class ConfirmList:
    """The write confirmation: practices + sede + partial DNI (ADR 0025 as
    amended in ADR 0033). Name, doctor stamp and diagnosis are never fields
    here, so they cannot leak into the bubble."""

    practices: tuple[str, ...]
    sede: str | None
    dni_last4: str | None
    unread_count: int = 0
    unclear: bool = False
    note: str | None = None
    from_order: bool = True


@dataclass(frozen=True)
class InvitePhoto:
    """Ask for an order photo. `retake=True` is the 'I could not read it,
    send it again' variant, not a different act."""

    retake: bool = False


@dataclass(frozen=True)
class AckPhoto:
    pass


@dataclass(frozen=True)
class Waiting:
    kind: WaitingKind


@dataclass(frozen=True)
class Handoff:
    """Pass the thread to a person. `reason` is the machine label (logs,
    `derive_to_human`); `kind` selects the patient-facing template; `dossier`
    is what the operator should see, never recited back."""

    reason: str
    dossier: dict[str, Any] = field(default_factory=dict)
    kind: HandoffKind = "generic"


@dataclass(frozen=True)
class Refuse:
    kind: RefuseKind
    reply_text: str | None = None  # optional Haiku/stub phrasing for out_of_scope


@dataclass(frozen=True)
class Closing:
    """The order is done (written, or the F2 read-only 'acercate')."""

    sede_name: str
    protocol_number: str | None = None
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
