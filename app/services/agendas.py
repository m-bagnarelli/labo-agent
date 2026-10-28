"""Agendas at work: free slots, a booking under the agenda's lock, where an
address is and what a home visit costs (ADR 0107).

Code computes all of it; the model only offers what this module returns and
never writes a slot or an amount of its own (ADR 0061, principle 1).
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.agenda import AgendaHours, AgendaRules, HomeVisit, Place
from app.models import Agenda, AgendaBooking
from app.providers.georef import GeorefClient, distance_km
from app.repositories.agendas import AgendaRepository
from app.services.order_date import ARGENTINA


class SlotTaken(Exception):
    """The slot is full, outside the agenda's days, hours, notice or window."""


@dataclass(frozen=True)
class Slot:
    starts_at: datetime
    ends_at: datetime
    # None: no limit.
    places_left: int | None


def rules_of(agenda: Agenda) -> AgendaRules:
    return AgendaRules(
        slot_minutes=agenda.slot_minutes,
        notice_days=agenda.notice_days,
        window_days=agenda.window_days,
        hours=[AgendaHours.model_validate(h) for h in agenda.hours],
    )


def _window(rules: AgendaRules, now: datetime) -> tuple[date, date]:
    today = now.astimezone(ARGENTINA).date()
    return today + timedelta(days=rules.notice_days), today + timedelta(days=rules.window_days)


def free_slots(rules: AgendaRules, booked: dict[datetime, int], now: datetime) -> list[Slot]:
    """Every slot from `notice_days` after today up to `window_days` after
    today (Argentina's dates), not yet started and not full. Rows of one day
    starting at the same minute add their places up."""
    first_day, last_day = _window(rules, now)
    step = timedelta(minutes=rules.slot_minutes)
    places: dict[datetime, int | None] = {}
    day = first_day
    while day <= last_day:
        for row in rules.hours:
            if row.weekday != day.weekday():
                continue
            start = datetime.combine(day, row.first, ARGENTINA)
            last = datetime.combine(day, row.last, ARGENTINA)
            while start <= last:
                if start in places:
                    previous = places[start]
                    places[start] = (
                        None if previous is None or row.places is None else (previous + row.places)
                    )
                else:
                    places[start] = row.places
                start += step
        day += timedelta(days=1)
    slots = []
    for start in sorted(places):
        if start <= now:
            continue
        limit = places[start]
        left = None if limit is None else limit - booked.get(start, 0)
        if left is not None and left <= 0:
            continue
        slots.append(Slot(start, start + step, left))
    return slots


async def open_slots(session: AsyncSession, agenda: Agenda, now: datetime) -> list[Slot]:
    rules = rules_of(agenda)
    first_day, last_day = _window(rules, now)
    since = datetime.combine(first_day, datetime.min.time(), ARGENTINA)
    until = datetime.combine(last_day + timedelta(days=1), datetime.min.time(), ARGENTINA)
    booked = await AgendaRepository(session).booked_counts(agenda.id, since, until)
    return free_slots(rules, booked, now)


async def book(
    session: AsyncSession,
    agenda: Agenda,
    *,
    request_id: uuid.UUID,
    conversation_id: uuid.UUID | None,
    starts_at: datetime,
    details: dict,
    now: datetime,
) -> AgendaBooking:
    """Book `starts_at` for the request inside the caller's transaction.
    Raises `SlotTaken` when the slot is not free once the agenda is locked;
    a request already booked moves to the new slot (its old booking is
    cancelled, never deleted)."""
    repo = AgendaRepository(session)
    await repo.lock(agenda.id)
    previous = await repo.booking_for_request(request_id)
    if previous is not None and previous.starts_at == starts_at:
        # Booked again into the slot it already holds: nothing to change.
        previous.details = details
        await session.flush()
        return previous
    slot = next(
        (s for s in await open_slots(session, agenda, now) if s.starts_at == starts_at), None
    )
    if slot is None:
        raise SlotTaken(starts_at.isoformat())
    if previous is not None:
        previous.status = "cancelled"
        previous.cancelled_at = now
        await session.flush()
    booking = AgendaBooking(
        id=uuid.uuid4(),
        tenant_id=agenda.tenant_id,
        agenda_id=agenda.id,
        request_id=request_id,
        conversation_id=conversation_id,
        starts_at=slot.starts_at,
        ends_at=slot.ends_at,
        status="booked",
        details=details,
    )
    session.add(booking)
    await session.flush()
    return booking


@dataclass(frozen=True)
class HomeVisitQuote:
    km: float
    # Whole pesos; None when the agenda has no origin or bands to price with,
    # or the address is beyond the last band.
    amount: int | None
    reached: bool
    exempt: bool


def quote(settings: HomeVisit, place: Place, insurer_key: str | None) -> HomeVisitQuote:
    """The straight-line km from the origin (one decimal) and the price of
    the first band that reaches it; an exempt insurer's patient pays 0."""
    if settings.origin is None:
        return HomeVisitQuote(km=0.0, amount=None, reached=True, exempt=False)
    km = round(distance_km((settings.origin.lat, settings.origin.lon), (place.lat, place.lon)), 1)
    if not settings.bands:
        return HomeVisitQuote(km=km, amount=None, reached=True, exempt=False)
    band = next((b for b in settings.bands if km <= b.up_to_km), None)
    if band is None:
        return HomeVisitQuote(km=km, amount=None, reached=False, exempt=False)
    if insurer_key and insurer_key in settings.exempt_insurers:
        return HomeVisitQuote(km=km, amount=0, reached=True, exempt=True)
    return HomeVisitQuote(km=km, amount=band.amount, reached=True, exempt=False)


@dataclass(frozen=True)
class Location:
    # Addresses Georef found in the locality, each exact.
    candidates: list[Place]
    # The locality's centroid; None when Georef does not know the locality.
    area: Place | None


async def locate(
    georef: GeorefClient, address: str, locality: str, near: tuple[float, float] | None = None
) -> Location:
    """Where «street number» in `locality` is. Raises `GeorefUnavailable`."""
    areas = await georef.areas(locality, near=near)
    if not areas:
        return Location(candidates=[], area=None)
    area = areas[0]
    found = await georef.addresses(address, area)

    def place(normalized: str, lat: float, lon: float, exact: bool) -> Place:
        return Place(
            written=address.strip(),
            locality=locality.strip(),
            normalized=normalized,
            lat=lat,
            lon=lon,
            exact=exact,
        )

    return Location(
        candidates=[place(f.normalized, f.lat, f.lon, True) for f in found],
        area=place(area.name, area.lat, area.lon, False),
    )


async def move(
    session: AsyncSession,
    agenda: Agenda,
    booking: AgendaBooking,
    *,
    starts_at: datetime,
    now: datetime,
    operator_id: uuid.UUID | None,
) -> AgendaBooking:
    """An operator moves a booking to another free slot of its agenda, under
    the agenda's lock. Raises `SlotTaken` when that slot is not free, or when
    the booking was cancelled meanwhile."""
    await AgendaRepository(session).lock(agenda.id)
    await session.refresh(booking)
    if booking.status != "booked":
        raise SlotTaken("cancelled")
    slot = next(
        (s for s in await open_slots(session, agenda, now) if s.starts_at == starts_at), None
    )
    if slot is None:
        raise SlotTaken(starts_at.isoformat())
    booking.starts_at = slot.starts_at
    booking.ends_at = slot.ends_at
    booking.updated_by = operator_id
    await session.flush()
    return booking


def cancel(booking: AgendaBooking, *, now: datetime, operator_id: uuid.UUID | None) -> None:
    """Free the booking's place; the row stays as history."""
    booking.status = "cancelled"
    booking.cancelled_at = now
    booking.updated_by = operator_id
