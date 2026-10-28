"""The laboratory's bookings, for the panel (ADR 0107): what the extraccionista
needs by day, and an operator cancelling or moving one.

Every operator of the laboratory manages them (it is front-desk work, not
configuration). Moving a booking takes a free slot of its agenda under the
agenda's lock, like the bot does; neither action messages the patient.
"""

import uuid
from datetime import UTC, date, datetime, time, timedelta

import structlog
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from app.admin.booking_view import BookingOut, booking_out
from app.admin.config import TenantUser
from app.models import Agenda, AgendaBooking
from app.repositories.agendas import AgendaRepository
from app.services.agendas import SlotTaken, cancel, move, open_slots
from app.services.order_date import ARGENTINA

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/admin/bookings", tags=["admin-bookings"])


class SlotOut(BaseModel):
    starts_at: datetime
    ends_at: datetime
    places_left: int | None


class MoveIn(BaseModel):
    starts_at: datetime


@router.get("", response_model=list[BookingOut])
async def list_bookings(
    request: Request, principal: TenantUser, day: date = Query(...)
) -> list[BookingOut]:
    """One day's bookings (Argentina's date), soonest first."""
    since = datetime.combine(day, time.min, ARGENTINA)
    async with request.app.state.sessionmaker() as session:
        rows = await AgendaRepository(session).bookings_between(
            principal.tenant_id, since, since + timedelta(days=1)
        )
    return [booking_out(row, name, phone) for row, name, phone in rows]


async def _booking_and_agenda(session, principal, booking_id) -> tuple[AgendaBooking, Agenda]:
    repo = AgendaRepository(session)
    booking = await repo.get_booking(principal.tenant_id, booking_id)
    if booking is None or booking.status != "booked":
        raise HTTPException(status_code=404, detail="booking not found")
    agenda = await repo.get(principal.tenant_id, booking.agenda_id)
    return booking, agenda


@router.get("/{booking_id}/slots", response_model=list[SlotOut])
async def free_slots_for(
    booking_id: uuid.UUID, request: Request, principal: TenantUser
) -> list[SlotOut]:
    """Where a booking can move: its agenda's free slots."""
    async with request.app.state.sessionmaker() as session:
        _, agenda = await _booking_and_agenda(session, principal, booking_id)
        slots = await open_slots(session, agenda, datetime.now(UTC))
    return [
        SlotOut(starts_at=s.starts_at, ends_at=s.ends_at, places_left=s.places_left) for s in slots
    ]


@router.post("/{booking_id}/move", response_model=BookingOut)
async def move_booking(
    booking_id: uuid.UUID, body: MoveIn, request: Request, principal: TenantUser
) -> BookingOut:
    """409 `slot_taken` when the slot is no longer free."""
    try:
        async with request.app.state.sessionmaker() as session, session.begin():
            booking, agenda = await _booking_and_agenda(session, principal, booking_id)
            await move(
                session,
                agenda,
                booking,
                starts_at=body.starts_at,
                now=datetime.now(UTC),
                operator_id=principal.operator_id,
            )
            out = booking_out(booking, agenda.name, None)
    except SlotTaken as exc:
        raise HTTPException(status_code=409, detail={"code": "slot_taken"}) from exc
    log.info("admin.booking_moved", booking=str(booking_id), operator=principal.username)
    return out


@router.post("/{booking_id}/cancel", status_code=204)
async def cancel_booking(booking_id: uuid.UUID, request: Request, principal: TenantUser) -> None:
    async with request.app.state.sessionmaker() as session, session.begin():
        booking, _ = await _booking_and_agenda(session, principal, booking_id)
        cancel(booking, now=datetime.now(UTC), operator_id=principal.operator_id)
    log.info("admin.booking_cancelled", booking=str(booking_id), operator=principal.username)
