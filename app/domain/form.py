"""The intake form: the one store of request facts (ADR 0061).

Pure domain, no I/O. Persisted as a `requests` row (the repository maps it).
The model never writes here directly: tools validate a value and then call
`record`. What is still needed is `missing()`, computed by code and shown to
the model every turn; whether a write may happen is decided by the
confirmation guard in the tools, which compares `fingerprint()` with the one
stored when the patient was shown the summary.

Precedence: the order photo is authoritative for practices (what the doctor
ordered); for everything else what the patient typed beats OCR.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field, PrivateAttr


class FactSource(StrEnum):
    STATED = "stated"
    FROM_ORDER = "from_order"


class Fact(BaseModel):
    value: Any
    source: FactSource
    at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class Practice(BaseModel):
    """One study, resolved against LabWin's nomenclator."""

    as_written: str
    abbreviation: str | None = None
    code: str | None = None
    name: str | None = None
    # Nomen rows that fit when several do and none was chosen yet:
    # [{"abbreviation", "name"}]. A person picks one (ADR 0073).
    candidates: list[dict] = Field(default_factory=list)
    # An operator took the line off the request: it named no study of its
    # own, like «UROCULTIVO» over its RTO DE COLONIAS / TIPIFICACION /
    # ANTIBIOGRAMA lines (ADR 0073).
    removed: bool = False

    def label(self) -> str:
        return (self.as_written or self.name or self.abbreviation or "").strip()

    @property
    def resolved(self) -> bool:
        """Matched to a Nomen row — an operator's choice (ADR 0073) or a
        lookup — which carries the row's name. An abbreviation alone is what
        vision read on the order, not a choice."""
        return bool(self.abbreviation and self.name)


class FormStatus(StrEnum):
    """Mirrors `requests.status`. NONE: nothing recorded yet."""

    NONE = "NONE"
    COLLECTING = "COLLECTING"
    EXTRACTING = "EXTRACTING"
    READY = "READY"
    WRITING = "WRITING"
    DONE = "DONE"
    HUMAN = "HUMAN"
    # The patient stopped answering for `CASE_IDLE` while the bot had it open (ADR 0090).
    ABANDONED = "ABANDONED"


class RequestKind(StrEnum):
    ORDER_PHOTO = "order_photo"
    WALK_IN = "estudio_sin_orden"


# Failed validations per field before code hands the thread to a person.
ATTEMPT_BUDGET = 3
# Unreadable photos before a person takes over (ADR 0020).
ATTEMPT_BUDGETS = {"order_photo": 2}

# Fields `record` accepts. `insurer` is a coverage-sheet row name. A home
# visit (ADR 0107) adds `home_visit`, `address` and `slot`.
FIELDS = (
    "practices",
    "insurer",
    "particular",
    "sede_id",
    "dni",
    "has_order",
    "home_visit",
    "address",
    "slot",
)

# Where the photo wins over the chat.
_ORDER_AUTHORITATIVE = frozenset({"practices"})

# Statuses in which the form is still being filled or confirmed.
OPEN_STATUSES = frozenset(
    {FormStatus.COLLECTING, FormStatus.EXTRACTING, FormStatus.READY, FormStatus.WRITING}
)


def _rank(field: str, source: FactSource) -> int:
    if field in _ORDER_AUTHORITATIVE:
        return {FactSource.STATED: 0, FactSource.FROM_ORDER: 1}[source]
    return {FactSource.FROM_ORDER: 0, FactSource.STATED: 1}[source]


class IntakeForm(BaseModel):
    id: UUID | None = None
    conversation_id: UUID | None = None
    tenant_id: UUID | None = None
    status: FormStatus = FormStatus.NONE
    order_id: UUID | None = None

    practices: Fact | None = None  # value: list[Practice as dict]
    unread_practice_count: int = 0
    insurer: Fact | None = None  # value: coverage-sheet row name
    particular: Fact | None = None  # value: bool
    sede_id: Fact | None = None  # value: tenant sede id
    dni: Fact | None = None  # value: 7–8 digits
    has_order: Fact | None = None  # value: bool
    # A home visit (ADR 0107). address: {"place": Place dict, "floor_apartment",
    # "directions", "confirmed": bool}; slot: {"starts_at", "ends_at", "label"}.
    home_visit: Fact | None = None  # value: bool
    address: Fact | None = None
    slot: Fact | None = None

    attempts: dict[str, int] = Field(default_factory=dict)
    confirmation_hash: str | None = None
    summary_sent_at: datetime | None = None
    # wa_message_id of the photo being read while status is EXTRACTING.
    awaiting_photo: str | None = None
    # What the laboratory resolved while the request was handed off, told to
    # the model on the next turn, then cleared (ADR 0073).
    resume_note: str | None = None
    # Addresses Georef offered for the patient to pick one (Place dicts).
    address_candidates: list[dict] = Field(default_factory=list)
    # The insurer that books this home visit itself (S11): no address, slot
    # nor booking. Set by code from the agenda.
    home_visit_by_insurer: str | None = None
    # The tenant's only sede, when it has one; set on load, not stored. An
    # open request takes it without asking.
    _sole_sede: str | None = PrivateAttr(default=None)
    # Whether an order needs the DNI: the `HClin` a LabWin write sends. A
    # laboratory without the API writes nothing (ADR 0100). The engine sets it
    # on load; the request row keeps a waiver so other reloads see it too.
    _dni_required: bool = PrivateAttr(default=True)

    # -- reading ---------------------------------------------------------------

    def value(self, field: str) -> Any:
        fact = getattr(self, field)
        return fact.value if fact is not None else None

    def practice_list(self, include_removed: bool = False) -> list[Practice]:
        """The practices on the form, without the lines an operator removed
        unless asked. Tolerates rows written before ADR 0061, which stored
        bare names or dicts without `as_written`."""
        out: list[Practice] = []
        raw = self.value("practices")
        for item in raw if isinstance(raw, list) else []:
            if isinstance(item, str) and item.strip():
                out.append(Practice(as_written=item.strip()))
            elif isinstance(item, dict):
                label = item.get("as_written") or item.get("name") or item.get("abbreviation")
                if label:
                    out.append(
                        Practice(
                            as_written=str(label),
                            abbreviation=item.get("abbreviation"),
                            code=item.get("code") or item.get("codigo"),
                            name=item.get("name"),
                            candidates=list(item.get("candidates") or []),
                            removed=bool(item.get("removed")),
                        )
                    )
        return out if include_removed else [p for p in out if not p.removed]

    @property
    def order_read(self) -> bool:
        """An order photo was read into this form."""
        return self.order_id is not None

    @property
    def kind(self) -> RequestKind | None:
        if self.order_read or self.value("has_order") is True:
            return RequestKind.ORDER_PHOTO
        if self.value("has_order") is False:
            return RequestKind.WALK_IN
        return None

    @property
    def is_open(self) -> bool:
        return self.status in OPEN_STATUSES

    def is_particular(self) -> bool:
        return self.value("particular") is True

    @property
    def is_home_visit(self) -> bool:
        return self.value("home_visit") is True

    @property
    def address_confirmed(self) -> bool:
        address = self.value("address")
        return isinstance(address, dict) and address.get("confirmed") is True

    def missing(self) -> list[str]:
        """What is still needed before the request can be completed.

        A walk-in (no order) needs the studies, coverage and sede; it never
        writes to LabWin, so no DNI (ADR 0060). An order needs the photo read,
        coverage, sede and DNI — no DNI either when the laboratory has no LabWin
        API (`require_dni`, ADR 0100). Coverage and DNI are not asked for until the
        photo is read (or while it is unknown whether there is an order): the
        order usually carries both.
        """
        needed: list[str] = []
        from_order_later = False
        if not self.order_read:
            has_order = self.value("has_order")
            if has_order is None:
                needed.append("has_order")
                from_order_later = True
            elif has_order is True:
                needed.append("order_photo")
                from_order_later = True
            elif not self.practice_list():
                needed.append("practices")
        if not from_order_later and not self.is_particular() and self.value("insurer") is None:
            needed.append("insurer")
        # A home visit: where (read back and confirmed), then when (ADR 0107).
        # Its sede is the agenda's, set by code when the visit starts.
        if self.is_home_visit and not self.home_visit_by_insurer:
            if self.value("address") is None:
                needed.append("address")
            elif not self.address_confirmed:
                needed.append("address_confirmation")
            elif self.value("slot") is None:
                needed.append("slot")
        if self.value("sede_id") is None:
            needed.append("sede_id")
        if (
            not from_order_later
            and self.kind is RequestKind.ORDER_PHOTO
            and self._dni_required
            and self.value("dni") is None
        ):
            needed.append("dni")
        return needed

    # -- writing ---------------------------------------------------------------

    def record(self, field: str, value: Any, source: FactSource = FactSource.STATED) -> bool:
        """Put a validated value on the form. Returns whether it changed.

        A weaker source never replaces a stronger one; the same source always
        replaces (the patient changing their mind). Insurer and particular
        exclude each other, so the same rule holds across them: an order
        reading never clears a coverage the patient stated. Any change to a
        form that was already shown to the patient voids that confirmation.
        """
        if field not in FIELDS:
            raise ValueError(f"unknown form field {field!r}")
        if value is None:
            return False
        current: Fact | None = getattr(self, field)
        if current is not None and _rank(field, source) < _rank(field, current.source):
            return False
        rival = self._coverage_rival(field, value)
        if rival is not None and _rank(field, source) < _rank(field, rival.source):
            return False
        if current is not None and current.value == value and current.source == source:
            return False
        setattr(self, field, Fact(value=value, source=source))
        if field == "particular" and value is True:
            self.insurer = None
        if field == "insurer":
            self.particular = None
        if self.status is FormStatus.NONE:
            self.status = FormStatus.COLLECTING
        self._settle_sole_sede()
        if self.status is FormStatus.READY and self.fingerprint() != self.confirmation_hash:
            self.status = FormStatus.COLLECTING
            self.confirmation_hash = None
            self.summary_sent_at = None
        return True

    @property
    def dni_required(self) -> bool:
        return self._dni_required

    def require_dni(self, required: bool) -> None:
        """Whether an order waits for the DNI: only when it is written to
        LabWin (`Tenant.has_labwin_api`). One read from the order is kept."""
        self._dni_required = required

    def assume_sole_sede(self, sede_id: str | None) -> None:
        """The lab has only this sede: an open request gets it, and one opened
        later gets it as soon as it opens, so `sede_id` is never missing."""
        self._sole_sede = sede_id
        self._settle_sole_sede()

    def _settle_sole_sede(self) -> None:
        if self._sole_sede and self.sede_id is None and self.is_open:
            self.sede_id = Fact(value=self._sole_sede, source=FactSource.STATED)

    def _coverage_rival(self, field: str, value: Any) -> Fact | None:
        """The coverage fact that recording `field=value` would clear."""
        if field == "particular" and value is True:
            return self.insurer
        if field == "insurer" and self.is_particular():
            return self.particular
        return None

    def note_failure(self, field: str) -> int:
        """Count one failed validation. Returns the attempts used so far."""
        self.attempts[field] = self.attempts.get(field, 0) + 1
        return self.attempts[field]

    def budget_spent(self, field: str) -> bool:
        return self.attempts.get(field, 0) >= ATTEMPT_BUDGETS.get(field, ATTEMPT_BUDGET)

    def start_photo(self, wa_message_id: str) -> None:
        """A photo arrived: read it. Voids any confirmation already shown —
        the order being confirmed may be about to change."""
        if self.status is FormStatus.NONE:
            self.status = FormStatus.COLLECTING
        self.record("has_order", True)
        self.status = FormStatus.EXTRACTING
        self.awaiting_photo = wa_message_id
        self.confirmation_hash = None
        self.summary_sent_at = None

    def fingerprint(self) -> str:
        """Hash of what the patient confirms. Changes if anything written changes."""
        payload = {
            # `removed` left out: a summary shown before the field existed
            # still matches (removed lines are not listed at all).
            "practices": [p.model_dump(exclude={"removed"}) for p in self.practice_list()],
            "unread": self.unread_practice_count,
            "insurer": self.value("insurer"),
            "particular": self.value("particular"),
            "sede_id": self.value("sede_id"),
            "dni": self.value("dni"),
            "order_id": str(self.order_id) if self.order_id else None,
        }
        # Only home visits add keys: a summary shown before ADR 0107 still matches.
        if self.is_home_visit:
            address = self.value("address") or {}
            payload["home_visit"] = {
                "by_insurer": self.home_visit_by_insurer,
                "place": (address.get("place") or {}).get("normalized"),
                "floor_apartment": address.get("floor_apartment"),
                "directions": address.get("directions"),
                "slot": (self.value("slot") or {}).get("starts_at"),
            }
        encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(encoded.encode()).hexdigest()

    def state_for_model(self) -> dict:
        """What the model sees about the request each turn. No DNI digits."""
        dni = self.value("dni")
        return {
            "status": self.status.value,
            "kind": self.kind.value if self.kind else None,
            "order_read": self.order_read,
            # A study of several practices (ADR 0079) is one line per practice.
            "practices": list(dict.fromkeys(p.label() for p in self.practice_list())),
            "unread_practice_count": self.unread_practice_count,
            "insurer": self.value("insurer"),
            "particular": self.value("particular"),
            "sede_id": self.value("sede_id"),
            "dni_last4": dni[-4:] if isinstance(dni, str) and len(dni) >= 4 else None,
            "has_order": self.value("has_order"),
            **self._home_visit_state(),
            "missing": self.missing(),
            "awaiting_confirmation": self.status is FormStatus.READY,
        }

    def _home_visit_state(self) -> dict:
        if not self.is_home_visit:
            return {}
        address = self.value("address") or {}
        place = address.get("place") or {}
        return {
            "home_visit": True,
            "address": place.get("normalized"),
            "address_confirmed": self.address_confirmed,
            "address_candidates": [c.get("normalized") for c in self.address_candidates],
            "slot": (self.value("slot") or {}).get("label"),
            "scheduled_by_insurer": self.home_visit_by_insurer,
        }
