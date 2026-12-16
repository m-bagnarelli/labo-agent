"""The LabWin TXT files in the panel (ADR 0109): the orders waiting for one,
generating a sede's file, and downloading it.

Every operator of the laboratory uses it (loading orders is front-desk work).
Nothing is sent anywhere: the operator downloads the file and imports it in
LabWin. The break-glass bearer sees every tenant and so generates none.
"""

import uuid
from datetime import UTC, datetime

import structlog
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
from sqlalchemy import select

from app.admin.config import TenantUser, _tenant_slug
from app.models import LabwinExport, LabwinExportItem, Order, Sede
from app.providers.storage import StorageError
from app.repositories.coverage import CoverageRepository
from app.services.labwin_export import (
    EXPORTED,
    ExportNotConfigured,
    export_sede,
    preview_reasons,
)

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/admin/labwin-exports", tags=["admin-labwin-exports"])

# How many generated files the panel lists, newest first.
MAX_FILES = 50
DOWNLOAD_URL_TTL_SECONDS = 120


class SedeOut(BaseModel):
    id: uuid.UUID
    name: str


class FileOut(BaseModel):
    id: uuid.UUID
    sede: str
    filename: str
    order_count: int
    created_by: str
    created_at: datetime


class QueuedOut(BaseModel):
    order_id: uuid.UUID
    conversation_id: uuid.UUID
    patient: str
    sede: str
    queued_at: datetime
    # Why the order would not go in the file now; empty: it goes in the next one.
    held_reasons: list[str]


class ExportsOut(BaseModel):
    # False: the laboratory's numbering is not set, so no file can be generated.
    configured: bool
    sedes: list[SedeOut]
    queued: list[QueuedOut]
    files: list[FileOut]


class GenerateIn(BaseModel):
    sede_id: uuid.UUID


class GenerateOut(BaseModel):
    file: FileOut | None
    exported: int
    held: int


def _tenant_config(request: Request, slug: str):
    return (getattr(request.app.state, "tenants", None) or {}).get(slug)


@router.get("", response_model=ExportsOut)
async def list_exports(request: Request, principal: TenantUser) -> ExportsOut:
    slug = await _tenant_slug(request, principal.tenant_id)
    config = _tenant_config(request, slug)
    txt = config.labwin_txt if config is not None else None
    async with request.app.state.sessionmaker() as session:
        sedes = {
            row.id: row
            for row in (
                await session.execute(
                    select(Sede).where(Sede.tenant_id == principal.tenant_id).order_by(Sede.name)
                )
            ).scalars()
        }
        items = (
            await session.execute(
                select(LabwinExportItem)
                .where(
                    LabwinExportItem.tenant_id == principal.tenant_id,
                    LabwinExportItem.status != EXPORTED,
                )
                .order_by(LabwinExportItem.queued_at)
            )
        ).scalars()
        entries = await CoverageRepository(session).list_entries(principal.tenant_id)
        queued = []
        for item in items:
            order = await session.get(Order, item.order_id)
            queued.append(
                QueuedOut(
                    order_id=item.order_id,
                    conversation_id=order.conversation_id,
                    patient=(order.extraction or {}).get("patient_full_name") or "",
                    sede=sedes[item.sede_id].name,
                    queued_at=item.queued_at,
                    held_reasons=await preview_reasons(session, item, txt, entries),
                )
            )
        files = (
            await session.execute(
                select(LabwinExport)
                .where(LabwinExport.tenant_id == principal.tenant_id)
                .order_by(LabwinExport.created_at.desc())
                .limit(MAX_FILES)
            )
        ).scalars()
        return ExportsOut(
            configured=txt is not None,
            sedes=[SedeOut(id=row.id, name=row.name) for row in sedes.values()],
            queued=queued,
            files=[_file_out(row, sedes[row.sede_id]) for row in files],
        )


@router.post("", response_model=GenerateOut)
async def generate(request: Request, principal: TenantUser, body: GenerateIn) -> GenerateOut:
    """The sede's file from every queued order that maps; the rest stay held."""
    slug = await _tenant_slug(request, principal.tenant_id)
    config = _tenant_config(request, slug)
    storage = getattr(request.app.state, "storage", None)
    async with request.app.state.sessionmaker() as session:
        sede = await session.get(Sede, body.sede_id)
    if sede is None or sede.tenant_id != principal.tenant_id:
        raise HTTPException(status_code=404, detail="sede not found")
    if config is None or config.labwin_txt is None:
        raise HTTPException(status_code=409, detail="the laboratory's LabWin TXT is not set up")
    if storage is None:
        raise HTTPException(status_code=503, detail="file storage is not configured")
    try:
        result = await export_sede(
            request.app.state.sessionmaker,
            storage,
            tenant=config,
            tenant_id=principal.tenant_id,
            sede_id=sede.id,
            created_by=principal.username or "token",
            now=datetime.now(UTC),
        )
    except ExportNotConfigured as exc:
        raise HTTPException(status_code=409, detail="the LabWin TXT is not set up") from exc
    except StorageError as exc:
        log.warning("admin.labwin_export_upload_failed", error=str(exc))
        raise HTTPException(status_code=502, detail="could not store the file") from exc
    return GenerateOut(
        file=_file_out(result.export, sede) if result.export else None,
        exported=result.exported,
        held=result.held,
    )


@router.get("/{export_id}/download")
async def download(request: Request, principal: TenantUser, export_id: uuid.UUID):
    """A short-lived link to the file, saved under its name."""
    storage = getattr(request.app.state, "storage", None)
    async with request.app.state.sessionmaker() as session:
        export = await session.get(LabwinExport, export_id)
    if export is None or export.tenant_id != principal.tenant_id:
        raise HTTPException(status_code=404, detail="file not found")
    if storage is None:
        raise HTTPException(status_code=503, detail="file storage is not configured")
    try:
        url = await storage.presigned_url(
            export.object_key, expires_in=DOWNLOAD_URL_TTL_SECONDS, filename=export.filename
        )
    except StorageError as exc:
        log.warning("admin.labwin_export_link_failed", error=str(exc))
        raise HTTPException(status_code=502, detail="could not read the file") from exc
    return RedirectResponse(url, status_code=307)


def _file_out(row: LabwinExport, sede: Sede) -> FileOut:
    return FileOut(
        id=row.id,
        sede=sede.name,
        filename=row.filename,
        order_count=row.order_count,
        created_by=row.created_by,
        created_at=row.created_at,
    )
