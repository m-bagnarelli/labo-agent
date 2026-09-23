"""Dialogue acts: what the desk decided to do this turn.

Phase 4 of the mostrador redesign. `decide()` (app/services/turn.py) is the
only producer; `compose_reply` writes the WhatsApp line from a `ReplyBrief`
built from these acts (ADR 0043). The model never picks an act
(AGENTS.md principle 1).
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
    """Answer a question. Structured kinds carry facts in `payload`
    (hours, a coverage verdict, a preparation quote); compose writes the
    sentence from the ReplyBrief. Inherited sheet/hours strings are appended
    by code (`cite_verbatim`), never rewritten.

    Coverage `payload` shapes:
    - insurer-only: `{name}` — we take that sheet row (ADR 0040).
      `{verdict: rejected, as_written}` — we do not take that name (ADR 0051).
      Empty payload — ambiguous; compose asks them to specify. Never
      `conditions_text`.
    - practice-scoped: `{scope: "practice", name, practice, verdict, excerpt?}`
      where `verdict` is `covered` or `conditioned`; `decide()` never emits
      this act for an uninterpretable sheet row (those go to `Handoff`).
      `particular_asked` is set when the patient asked the particular price.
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

    Extra fields exist so today's policy can be expressed without new act
    types: a failed parse (`invalid`), the inferred label for a yes/no, the
    tenant's sede names (legacy), or `sede_sheet` (inherited address/hours
    pasted by code — ADR 0052).
    """

    slot: Slot
    mode: AskMode = "open"
    invalid: bool = False
    inferred_label: str | None = None
    candidates: tuple[str, ...] = ()
    insurer_as_written: str | None = None
    sede_names: str | None = None
    # Inherited sede fact sheet (name / address / hours), pasted by code.
    sede_sheet: str | None = None


@dataclass(frozen=True)
class ConfirmList:
    """The write confirmation: practices + sede + insurer + partial DNI
    (ADR 0025 as amended in ADR 0033 / 0053). Name, doctor stamp and
    diagnosis are never fields here, so they cannot leak into the bubble."""

    practices: tuple[str, ...]
    sede: str | None
    dni_last4: str | None
    insurer: str | None = None  # settled sheet name, or "particular"
    unread_count: int = 0
    unclear: bool = False
    note: str | None = None  # machine token e.g. "sede_changed"; never Spanish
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
    `derive_to_human`); `kind` is a fact for compose; `dossier`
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
    """The order is done (written, or a sin-orden walk-in).

    ``walk_in`` is estudio_sin_orden once the sede is known (ADR 0060): no
    LabWin write, no protocol. Compose says to come to that sede.
    """

    sede_name: str
    protocol_number: str | None = None
    coverage_name: str | None = None
    conditions_text: str | None = None
    requires_authorization: bool = False
    order_validity_days: int | None = None
    preparation: str | None = None
    opening_hours: str | None = None
    walk_in: bool = False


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
