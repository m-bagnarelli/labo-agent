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

from app.admin.config import ConfigAdmin, TenantUser, _tenant_slug
from app.domain.agenda import AgendaHours, AgendaKind, DistanceBand, HomeVisit, Place
from app.models import Agenda
from app.providers.georef import GeorefUnavailable
from app.providers.knowledge import normalize
from app.repositories.agendas import AgendaRepository
from app.repositories.coverage import CoverageRepository
from app.services.agendas import locate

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
        if self.notice_days > self.window_days:
            raise ValueError("the notice is longer than the window: no slot would be offered")
        if self.kind == AgendaKind.HOME_VISIT and self.home_visit is None:
            self.home_visit = HomeVisit()
        return self


class ExemptInsurerOut(BaseModel):
    key: str
    # The insurer's name in the coverage list; null when it is no longer
    # there (renamed or removed): its patients would be charged.
    name: str | None


class InsurerScheduledOut(BaseModel):
    key: str
    # null when the key is no longer in the coverage list.
    name: str | None
    text: str


class HomeVisitOut(BaseModel):
    origin: Place | None
    sede_id: str
    bands: list[DistanceBand]
    exempt_insurers: list[ExemptInsurerOut]
    insurer_scheduled: list[InsurerScheduledOut] = []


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


class SedeOut(BaseModel):
    id: str
    name: str


class AgendaListOut(BaseModel):
    can_edit: bool
    agendas: list[AgendaOut]
    # The laboratory's sedes, to pick the one a home visit belongs to.
    sedes: list[SedeOut]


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
            sede_id=settings.sede_id,
            bands=settings.bands,
            exempt_insurers=[
                ExemptInsurerOut(key=key, name=insurer_names.get(key))
                for key in settings.exempt_insurers
            ],
            insurer_scheduled=[
                InsurerScheduledOut(key=row.key, name=insurer_names.get(row.key), text=row.text)
                for row in settings.insurer_scheduled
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


async def _sedes(request: Request, tenant_id: uuid.UUID) -> list:
    config = getattr(request.app.state, "tenants", {}).get(await _tenant_slug(request, tenant_id))
    return list(config.sedes) if config is not None else []


async def _check_sede(request: Request, tenant_id: uuid.UUID, body: AgendaIn) -> None:
    """A home visit belongs to one of the laboratory's sedes; with several,
    the admin must pick it. 422 `unknown_sede` / `sede_required`."""
    if body.home_visit is None:
        return
    ids = [sede.id for sede in await _sedes(request, tenant_id)]
    chosen = body.home_visit.sede_id
    if chosen and chosen not in ids:
        raise HTTPException(status_code=422, detail={"code": "unknown_sede"})
    if not chosen and len(ids) > 1:
        raise HTTPException(status_code=422, detail={"code": "sede_required"})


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
        rows = await AgendaRepository(session).for_tenant(principal.tenant_id)
        names = await _insurer_names(session, principal.tenant_id)
    sedes = await _sedes(request, principal.tenant_id)
    return AgendaListOut(
        can_edit=principal.role == "admin",
        agendas=[_agenda_out(row, names) for row in rows],
        sedes=[SedeOut(id=sede.id, name=sede.name) for sede in sedes],
    )


@router.post("", response_model=AgendaOut, status_code=201)
async def create_agenda(body: AgendaIn, request: Request, principal: ConfigAdmin) -> AgendaOut:
    """409 `duplicate_name`, or `active_home_visit_exists` when the
    laboratory already has an active home-visit agenda."""
    await _check_sede(request, principal.tenant_id, body)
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
    await _check_sede(request, principal.tenant_id, body)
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
        await repo.lock(agenda_id)
        if await repo.has_bookings(agenda_id):
            raise HTTPException(status_code=409, detail={"code": "has_bookings"})
        await session.delete(row)
    log.info("admin.config.agenda_deleted", agenda=str(agenda_id))
    return Response(status_code=204)


@router.post("/locate", response_model=LocateOut)
async def locate_origin(body: LocateIn, request: Request, principal: ConfigAdmin) -> LocateOut:
    """Where an address is, to pick a home-visit agenda's origin. 503
    `georef_unavailable` when Georef does not answer."""
    try:
        location = await locate(request.app.state.georef, body.address, body.locality)
    except GeorefUnavailable as exc:
        raise HTTPException(status_code=503, detail={"code": "georef_unavailable"}) from exc
    return LocateOut(candidates=location.candidates, area=location.area)
