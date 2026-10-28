"""The laboratory's preparation texts in the panel (ADR 0108).

Every operator reads them; only an `admin` creates, edits or deletes one. A
preparation is a title, the text the patient gets verbatim, and the practices
from the laboratory's catalog it applies to. One practice belongs to at most
one preparation: two texts for one study would contradict each other (24 h
urine from 7:00, VMA from 8:00 after a diet). One with no practices is
pending: shown here, never sent. Every write drops the tenant's cached
tables, so the next closing quotes the new text.
"""

import uuid
from typing import Literal

import structlog
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.exc import IntegrityError

from app.admin.config import ConfigAdmin, TenantUser, _tenant_slug
from app.admin.practices import _invalidate
from app.admin.prices import _catalog_names, _catalog_rows
from app.models import StudyPreparation
from app.providers.knowledge import normalize
from app.repositories.study_preparations import StudyPreparationRepository
from app.services.practice_resolution import CannotResolve, practices_in_nomen

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/admin/config/preparations", tags=["admin-config"])


class PreparationPracticeOut(BaseModel):
    abrev: str
    # Empty when the catalog no longer has the abbreviation.
    nombre: str


class PreparationOut(BaseModel):
    id: uuid.UUID
    title: str
    body: str
    practices: list[PreparationPracticeOut]
    # sent: closings quote it · pending: no practices yet, never sent.
    status: Literal["sent", "pending"]


class PreparationListOut(BaseModel):
    can_edit: bool
    rows: list[PreparationOut]


class PreparationIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    # Under WhatsApp's 4096 per message, with room for the closing around it.
    body: str = Field(min_length=1, max_length=3500)
    # Catalog abbreviations, exact case; empty: pending.
    abrevs: list[str] = Field(default_factory=list, max_length=60)


def _row_out(row: StudyPreparation, names: dict[str, str]) -> PreparationOut:
    return PreparationOut(
        id=row.id,
        title=row.title,
        body=row.body,
        practices=[
            PreparationPracticeOut(abrev=a, nombre=names.get(a, "")) for a in row.abbreviations
        ],
        status="sent" if row.abbreviations else "pending",
    )


def _clean(body: PreparationIn) -> tuple[str, str, str]:
    title, text = body.title.strip(), body.body.strip()
    key = normalize(title)
    if not key or not text:
        raise HTTPException(status_code=422, detail="title and body are required")
    return title, key, text


async def _checked(
    repo: StudyPreparationRepository,
    session,
    tenant_id: uuid.UUID,
    body: PreparationIn,
    key: str,
    *,
    besides: uuid.UUID | None = None,
) -> list[str]:
    """The abbreviations to store, after the catalog, the title and the
    one-preparation-per-practice checks (under the tenant's lock)."""
    await repo.lock(tenant_id)
    other = await repo.by_title(tenant_id, key)
    if other is not None and other.id != besides:
        raise HTTPException(status_code=409, detail={"code": "title_taken", "title": other.title})
    if not any(a.strip() for a in body.abrevs):
        return []
    try:
        found = practices_in_nomen(body.abrevs, await _catalog_rows(session, tenant_id))
    except CannotResolve as exc:
        raise HTTPException(
            status_code=409, detail={"code": "unknown_practice", "message": str(exc)}
        ) from exc
    abbreviations = [str(r["Abrev"]) for r in found]
    taken = await repo.holders(tenant_id, abbreviations, besides=besides)
    for abbreviation in abbreviations:
        if abbreviation in taken:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "practice_taken",
                    "abrev": abbreviation,
                    "title": taken[abbreviation],
                },
            )
    return abbreviations


@router.get("", response_model=PreparationListOut)
async def list_preparations(request: Request, principal: TenantUser) -> PreparationListOut:
    async with request.app.state.sessionmaker() as session:
        rows = await StudyPreparationRepository(session).list_rows(principal.tenant_id)
        names = await _catalog_names(
            session, principal.tenant_id, {a for r in rows for a in r.abbreviations}
        )
    return PreparationListOut(
        can_edit=principal.role == "admin", rows=[_row_out(r, names) for r in rows]
    )


@router.post("", response_model=PreparationOut, status_code=201)
async def add_preparation(
    body: PreparationIn, request: Request, principal: ConfigAdmin
) -> PreparationOut:
    """409 `title_taken`, `unknown_practice` or `practice_taken` (with the
    abbreviation and the preparation that has it)."""
    slug = await _tenant_slug(request, principal.tenant_id)
    title, key, text = _clean(body)
    try:
        async with request.app.state.sessionmaker() as session, session.begin():
            repo = StudyPreparationRepository(session)
            abbreviations = await _checked(repo, session, principal.tenant_id, body, key)
            row = StudyPreparation(
                tenant_id=principal.tenant_id,
                title=title,
                title_key=key,
                body=text,
                abbreviations=abbreviations,
            )
            session.add(row)
            await session.flush()
            out = _row_out(
                row, await _catalog_names(session, principal.tenant_id, set(abbreviations))
            )
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail={"code": "title_taken"}) from exc
    await _invalidate(request, slug)
    log.info(
        "admin.config.preparation_added",
        tenant=slug,
        title=title,
        practices=abbreviations,
        operator=principal.username,
    )
    return out


@router.put("/{row_id}", response_model=PreparationOut)
async def update_preparation(
    row_id: uuid.UUID, body: PreparationIn, request: Request, principal: ConfigAdmin
) -> PreparationOut:
    slug = await _tenant_slug(request, principal.tenant_id)
    title, key, text = _clean(body)
    try:
        async with request.app.state.sessionmaker() as session, session.begin():
            repo = StudyPreparationRepository(session)
            # Locked before the read: a delete racing this edit is a 404, not a 500.
            await repo.lock(principal.tenant_id)
            row = await repo.get(principal.tenant_id, row_id)
            if row is None:
                raise HTTPException(status_code=404, detail="preparation not found")
            abbreviations = await _checked(
                repo, session, principal.tenant_id, body, key, besides=row.id
            )
            before = (row.title, list(row.abbreviations))
            row.title, row.title_key, row.body = title, key, text
            row.abbreviations = abbreviations
            await session.flush()
            out = _row_out(
                row, await _catalog_names(session, principal.tenant_id, set(abbreviations))
            )
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail={"code": "title_taken"}) from exc
    await _invalidate(request, slug)
    log.info(
        "admin.config.preparation_updated",
        tenant=slug,
        title_before=before[0],
        title=title,
        practices_before=before[1],
        practices=abbreviations,
        operator=principal.username,
    )
    return out


@router.delete("/{row_id}", status_code=204)
async def delete_preparation(
    row_id: uuid.UUID, request: Request, principal: ConfigAdmin
) -> Response:
    slug = await _tenant_slug(request, principal.tenant_id)
    async with request.app.state.sessionmaker() as session, session.begin():
        repo = StudyPreparationRepository(session)
        row = await repo.get(principal.tenant_id, row_id)
        if row is None:
            raise HTTPException(status_code=404, detail="preparation not found")
        title = row.title
        await session.delete(row)
    await _invalidate(request, slug)
    log.info(
        "admin.config.preparation_deleted", tenant=slug, title=title, operator=principal.username
    )
    return Response(status_code=204)
