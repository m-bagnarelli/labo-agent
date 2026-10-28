"""How a booking reads in the panel (ADR 0107): the bookings view and the
conversation's dossier share it."""

import uuid
from datetime import datetime

from pydantic import BaseModel

from app.domain.agenda import Place
from app.models import AgendaBooking


class HomeVisitDetailsOut(BaseModel):
    place: Place | None = None
    floor_apartment: str = ""
    directions: str = ""
    km: float | None = None
    amount: int | None = None
    exempt: bool = False
    map_url: str | None = None


class BookingOut(BaseModel):
    id: uuid.UUID
    agenda_id: uuid.UUID
    agenda_name: str
    conversation_id: uuid.UUID | None
    request_id: uuid.UUID
    wa_phone: str | None
    starts_at: datetime
    ends_at: datetime
    status: str
    home_visit: HomeVisitDetailsOut | None


def map_url(place: Place | None) -> str | None:
    if place is None:
        return None
    return f"https://www.google.com/maps?q={place.lat},{place.lon}"


def booking_out(row: AgendaBooking, agenda_name: str, wa_phone: str | None) -> BookingOut:
    home = None
    if row.details:
        home = HomeVisitDetailsOut.model_validate(row.details)
        home.map_url = map_url(home.place)
    return BookingOut(
        id=row.id,
        agenda_id=row.agenda_id,
        agenda_name=agenda_name,
        conversation_id=row.conversation_id,
        request_id=row.request_id,
        wa_phone=wa_phone,
        starts_at=row.starts_at,
        ends_at=row.ends_at,
        status=row.status,
        home_visit=home,
    )
