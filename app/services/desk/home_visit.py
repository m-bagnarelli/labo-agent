"""A home visit inside the desk (ADR 0107): what one turn knows about the
laboratory's home-visit agenda, the slot labels the patient picks from, and
the lines the summary and closings show. Code's text only; the model never
writes an address, a slot or an amount of its own."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime

from app.domain.agenda import HomeVisit, Place
from app.domain.form import IntakeForm
from app.providers.knowledge import normalize
from app.services.agendas import HomeVisitQuote, Slot, quote
from app.services.order_date import ARGENTINA

_WEEKDAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
_SHORT = ("lun", "mar", "mié", "jue", "vie", "sáb", "dom")


@dataclass(frozen=True)
class HomeVisitAgenda:
    """The active home-visit agenda as one turn sees it."""

    agenda_id: uuid.UUID
    sede_id: str | None
    patient_text: str
    settings: HomeVisit
    # Free slots when the turn was loaded; `complete_request` re-checks.
    slots: list[Slot] = field(default_factory=list)


def _clock(moment: datetime) -> str:
    local = moment.astimezone(ARGENTINA)
    return f"{local.hour}:{local.minute:02d}"


def slot_label(slot: Slot) -> str:
    """«martes 4/11, de 7:00 a 12:00»: what the patient picks and hears."""
    start = slot.starts_at.astimezone(ARGENTINA)
    day = f"{_WEEKDAYS[start.weekday()]} {start.day}/{start.month}"
    return f"{day}, de {_clock(slot.starts_at)} a {_clock(slot.ends_at)}"


def slot_title(slot: Slot) -> str:
    """«mar 4/11 · 7:00», a list row's title (WhatsApp: 24 characters)."""
    start = slot.starts_at.astimezone(ARGENTINA)
    return f"{_SHORT[start.weekday()]} {start.day}/{start.month} · {_clock(slot.starts_at)}"


def slot_fact(slot: Slot) -> dict:
    return {
        "starts_at": slot.starts_at.isoformat(),
        "ends_at": slot.ends_at.isoformat(),
        "label": slot_label(slot),
    }


def find_slot(slots: list[Slot], said: str) -> Slot | None:
    """The offered slot the patient picked, by its label or its title."""
    key = normalize(said)
    return next(
        (s for s in slots if key in (normalize(slot_label(s)), normalize(slot_title(s)))), None
    )


def address_place(form: IntakeForm) -> Place | None:
    address = form.value("address") or {}
    place = address.get("place")
    return Place.model_validate(place) if place else None


def address_text(form: IntakeForm) -> str:
    """The address as the patient confirms it: Georef's spelling (or what
    they wrote, when only the locality was found) plus floor/apartment."""
    address = form.value("address") or {}
    place = address_place(form)
    if place is None:
        return ""
    where = place.normalized if place.exact else f"{place.written}, {place.locality}"
    floor = (address.get("floor_apartment") or "").strip()
    return f"{where} ({floor})" if floor else where


def visit_quote(form: IntakeForm, settings: HomeVisit) -> HomeVisitQuote | None:
    place = address_place(form)
    if place is None:
        return None
    return quote(settings, place, insurer_key(form))


def insurer_key(form: IntakeForm) -> str | None:
    insurer = None if form.is_particular() else form.value("insurer")
    return normalize(insurer) if insurer else None


def scheduling_text(form: IntakeForm, settings: HomeVisit) -> str | None:
    """S11: the text for a home visit whose insurer books it itself."""
    if not form.is_home_visit:
        return None
    return settings.scheduling_text(insurer_key(form))


@dataclass(frozen=True)
class HomeVisitLines:
    """What the summary and closings show for a home visit. `insurer_text`:
    the insurer books it itself (S11) — no address, slot nor price."""

    address: str
    directions: str
    slot: str
    amount: int | None
    exempt: bool
    insurer_text: str = ""


def lines_for(form: IntakeForm, settings: HomeVisit) -> HomeVisitLines | None:
    if not form.is_home_visit:
        return None
    by_insurer = scheduling_text(form, settings)
    if by_insurer:
        return HomeVisitLines("", "", "", None, False, insurer_text=by_insurer)
    priced = visit_quote(form, settings)
    address = form.value("address") or {}
    return HomeVisitLines(
        address=address_text(form),
        directions=(address.get("directions") or "").strip(),
        slot=(form.value("slot") or {}).get("label", ""),
        amount=priced.amount if priced else None,
        exempt=bool(priced and priced.exempt),
    )


def booking_details(form: IntakeForm, settings: HomeVisit) -> dict:
    """What a booking keeps of what the patient was promised."""
    address = form.value("address") or {}
    priced = visit_quote(form, settings)
    return {
        "place": address.get("place"),
        "floor_apartment": (address.get("floor_apartment") or "").strip(),
        "directions": (address.get("directions") or "").strip(),
        "km": priced.km if priced else None,
        "amount": priced.amount if priced else None,
        "exempt": bool(priced and priced.exempt),
    }
