"""«Configuración → Agendas»: the laboratory's bookable agendas (ADR 0107).

Every operator of the laboratory reads them; only an admin creates, edits or
deletes one. A home-visit agenda's origin is located with Georef from the
page (`/locate`) and saved as the admin picked it, so saving never depends on
Georef answering.
"""

import uuid
from typing import Literal

import structlog
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.exc import IntegrityError

from app.admin.config import ConfigAdmin, TenantUser
from app.domain.agenda import AgendaHours, AgendaKind, DistanceBand, HomeVisit, Place
from app.models import Agenda
from app.providers.georef import GeorefUnavailable
from app.providers.knowledge import normalize
from app.repositories.agendas import AgendaRepository
from app.repositories.coverage import CoverageRepository

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/admin/config/agendas", tags=["admin-config"])


class AgendaIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    kind: Literal["home_visit"]
    active: bool = True
    slot_minutes: int = Field(ge=5, le=720)
    notice_days: int = Field(default=0, ge=0, le=60)
    window_days: int = Field(ge=1, le=365)
    hours: list[AgendaHours] = Field(default_factory=list, max_length=50)
    patient_text: str = Field(default="", max_length=600)
    home_visit: HomeVisit | None = None

    @model_validator(mode="after")
    def _home_visit_settings(self) -> "AgendaIn":
        self.name = " ".join(self.name.split())
        if not self.name:
            raise ValueError("name is empty")
        if self.kind == AgendaKind.HOME_VISIT and self.home_visit is None:
            self.home_visit = HomeVisit()
        return self


class ExemptInsurerOut(BaseModel):
    key: str
    # The insurer's name in the coverage list; null when it is no longer
    # there (renamed or removed): its patients would be charged.
    name: str | None


class HomeVisitOut(BaseModel):
    origin: Place | None
    bands: list[DistanceBand]
    exempt_insurers: list[ExemptInsurerOut]


class AgendaOut(BaseModel):
    id: uuid.UUID
    name: str
    kind: str
    active: bool
    slot_minutes: int
    notice_days: int
    window_days: int
    hours: list[AgendaHours]
    patient_text: str
    home_visit: HomeVisitOut | None


class AgendaListOut(BaseModel):
    can_edit: bool
    agendas: list[AgendaOut]


class LocateIn(BaseModel):
    address: str = Field(default="", max_length=200)
    locality: str = Field(min_length=1, max_length=100)


class LocateOut(BaseModel):
    # The addresses Georef found in the locality, each exact.
    candidates: list[Place]
    # The locality's centroid; null when Georef does not know the locality.
    area: Place | None


def _agenda_out(row: Agenda, insurer_names: dict[str, str]) -> AgendaOut:
    home = None
    if row.home_visit is not None:
        settings = HomeVisit.model_validate(row.home_visit)
        home = HomeVisitOut(
            origin=settings.origin,
            bands=settings.bands,
            exempt_insurers=[
                ExemptInsurerOut(key=key, name=insurer_names.get(key))
                for key in settings.exempt_insurers
            ],
        )
    return AgendaOut(
        id=row.id,
        name=row.name,
        kind=row.kind,
        active=row.active,
        slot_minutes=row.slot_minutes,
        notice_days=row.notice_days,
        window_days=row.window_days,
        hours=[AgendaHours.model_validate(h) for h in row.hours],
        patient_text=row.patient_text,
        home_visit=home,
    )


def _fill(row: Agenda, body: AgendaIn, operator_id: uuid.UUID | None) -> None:
    row.name = body.name
    row.kind = body.kind
    row.active = body.active
    row.slot_minutes = body.slot_minutes
    row.notice_days = body.notice_days
    row.window_days = body.window_days
    row.hours = [h.model_dump(mode="json") for h in body.hours]
    row.patient_text = body.patient_text.strip()
    row.home_visit = body.home_visit.model_dump(mode="json") if body.home_visit else None
    row.updated_by = operator_id


async def _insurer_names(session, tenant_id: uuid.UUID) -> dict[str, str]:
    entries = await CoverageRepository(session).list_entries(tenant_id)
    return {normalize(entry.name): entry.name for entry in entries}


def _conflict(exc: IntegrityError) -> HTTPException:
    text = str(exc.orig)
    if "uq_agenda_one_active_home_visit" in text:
        code = "active_home_visit_exists"
    elif "uq_agenda_tenant_name" in text:
        code = "duplicate_name"
    else:
        raise exc
    return HTTPException(status_code=409, detail={"code": code})


@router.get("", response_model=AgendaListOut)
async def list_agendas(request: Request, principal: TenantUser) -> AgendaListOut:
    async with request.app.state.sessionmaker() as session:
        rows = await AgendaRepository(session).list(principal.tenant_id)
        names = await _insurer_names(session, principal.tenant_id)
    return AgendaListOut(
        can_edit=principal.role == "admin",
        agendas=[_agenda_out(row, names) for row in rows],
    )


@router.post("", response_model=AgendaOut, status_code=201)
async def create_agenda(body: AgendaIn, request: Request, principal: ConfigAdmin) -> AgendaOut:
    """409 `duplicate_name`, or `active_home_visit_exists` when the
    laboratory already has an active home-visit agenda."""
    try:
        async with request.app.state.sessionmaker() as session, session.begin():
            row = Agenda(id=uuid.uuid4(), tenant_id=principal.tenant_id)
            _fill(row, body, principal.operator_id)
            session.add(row)
            await session.flush()
            out = _agenda_out(row, await _insurer_names(session, principal.tenant_id))
    except IntegrityError as exc:
        raise _conflict(exc) from exc
    log.info("admin.config.agenda_created", agenda=str(row.id), kind=row.kind)
    return out


@router.put("/{agenda_id}", response_model=AgendaOut)
async def update_agenda(
    agenda_id: uuid.UUID, body: AgendaIn, request: Request, principal: ConfigAdmin
) -> AgendaOut:
    """Replace one agenda. Existing bookings keep what they promised."""
    try:
        async with request.app.state.sessionmaker() as session, session.begin():
            row = await AgendaRepository(session).get(principal.tenant_id, agenda_id)
            if row is None:
                raise HTTPException(status_code=404, detail="agenda not found")
            _fill(row, body, principal.operator_id)
            await session.flush()
            out = _agenda_out(row, await _insurer_names(session, principal.tenant_id))
    except IntegrityError as exc:
        raise _conflict(exc) from exc
    log.info("admin.config.agenda_updated", agenda=str(agenda_id), active=body.active)
    return out


@router.delete("/{agenda_id}", status_code=204)
async def delete_agenda(agenda_id: uuid.UUID, request: Request, principal: ConfigAdmin) -> Response:
    """409 `has_bookings`: an agenda that was ever booked is deactivated
    instead, so its bookings keep their agenda."""
    async with request.app.state.sessionmaker() as session, session.begin():
        repo = AgendaRepository(session)
        row = await repo.get(principal.tenant_id, agenda_id)
        if row is None:
            raise HTTPException(status_code=404, detail="agenda not found")
        if await repo.has_bookings(agenda_id):
            raise HTTPException(status_code=409, detail={"code": "has_bookings"})
        await session.delete(row)
    log.info("admin.config.agenda_deleted", agenda=str(agenda_id))
    return Response(status_code=204)


@router.post("/locate", response_model=LocateOut)
async def locate(body: LocateIn, request: Request, principal: ConfigAdmin) -> LocateOut:
    """Where an address is, to pick a home-visit agenda's origin. 503
    `georef_unavailable` when Georef does not answer."""
    georef = request.app.state.georef
    try:
        areas = await georef.areas(body.locality)
        if not areas:
            return LocateOut(candidates=[], area=None)
        area = areas[0]
        found = await georef.addresses(body.address, area)
    except GeorefUnavailable as exc:
        raise HTTPException(status_code=503, detail={"code": "georef_unavailable"}) from exc

    def place(normalized: str, lat: float, lon: float, exact: bool) -> Place:
        return Place(
            written=body.address.strip(),
            locality=body.locality.strip(),
            normalized=normalized,
            lat=lat,
            lon=lon,
            exact=exact,
        )

    return LocateOut(
        candidates=[place(f.normalized, f.lat, f.lon, True) for f in found],
        area=place(area.name, area.lat, area.lon, False),
    )
