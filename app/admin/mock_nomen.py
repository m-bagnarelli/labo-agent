"""Practices for the mock LabWin's nomenclator, added from the panel (ADR 0069).

Staging only: every route answers 404 unless this is not production *and* the
tenant's LabWin answers as `mock_labwin` (`LabwinTables.is_mock`, fails
closed). Added rows live in Postgres and are merged into the Nomen the bot
reads, so they survive deploys of both services; the mock itself is never
written. Operators read; only an `admin` adds or removes.

A practice is identified by its name as the bot matches it: a name equal to
an existing one once normalized, or with the same `spelling_key` (ADR 0068),
is refused — two rows under one key make every misspelling of it ambiguous,
and the bot would derive where it matched before. Aliases are the common
case — same Abrev/Codigo as an existing practice, another name.
"""

import uuid
from datetime import datetime

import structlog
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import IntegrityError

from app.admin.config import ConfigAdmin, TenantUser, _tenant_slug
from app.admin.router import AdminPrincipal
from app.models import MockNomenRow
from app.providers.knowledge import normalize
from app.repositories.mock_nomen import MockNomenRepository
from app.services.gates import spelling_key
from app.services.labwin_tables import LabwinTables, TablesUnavailable

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/admin/config/mock-nomen", tags=["admin-config"])


class PracticeIn(BaseModel):
    abrev: str = Field(min_length=1, max_length=16)
    nombre: str = Field(min_length=1, max_length=255)
    codigo: str = Field(default="", max_length=32)
    precio: str = Field(default="", max_length=32)

    @field_validator("abrev", "nombre", "codigo", "precio")
    @classmethod
    def _trim(cls, value: str) -> str:
        return " ".join(value.split())

    @field_validator("abrev", "nombre")
    @classmethod
    def _filled(cls, value: str) -> str:
        if not value:
            raise ValueError("empty")
        return value


class PracticeOut(BaseModel):
    abrev: str
    nombre: str
    codigo: str
    precio: str


class AddedPracticeOut(PracticeOut):
    id: uuid.UUID
    operator: str | None
    created_at: datetime


class MockNomenOut(BaseModel):
    can_edit: bool
    # Added from the panel, oldest first.
    added: list[AddedPracticeOut]
    # What mock_labwin itself answers (data.json).
    nomen: list[PracticeOut]


async def _mock_tenant(request: Request, principal: AdminPrincipal) -> tuple[str, LabwinTables]:
    """The tenant slug and tables, or 404 when practices cannot be added here."""
    tables: LabwinTables | None = getattr(request.app.state, "tables", None)
    slug = await _tenant_slug(request, principal.tenant_id)
    if (
        request.app.state.settings.environment == "production"
        or tables is None
        or not await tables.is_mock(slug)
    ):
        raise HTTPException(status_code=404, detail="mock nomenclator not available")
    return slug, tables


async def _nomen(tables: LabwinTables, slug: str) -> list[dict]:
    try:
        return (await tables.get(slug)).nomen
    except TablesUnavailable as exc:
        raise HTTPException(status_code=503, detail="labwin unavailable") from exc


def _practice(row: dict) -> PracticeOut:
    return PracticeOut(
        abrev=str(row.get("Abrev") or ""),
        nombre=str(row.get("Nombre") or ""),
        codigo=str(row.get("Codigo") or ""),
        precio=str(row.get("Precio") or ""),
    )


@router.get("", response_model=MockNomenOut)
async def list_practices(request: Request, principal: TenantUser) -> MockNomenOut:
    slug, tables = await _mock_tenant(request, principal)
    nomen = await _nomen(tables, slug)
    async with request.app.state.sessionmaker() as session:
        added = await MockNomenRepository(session).list_rows(principal.tenant_id)
    added_keys = {row.name_key for row, _ in added}
    return MockNomenOut(
        can_edit=principal.role == "admin",
        added=[
            AddedPracticeOut(
                id=row.id,
                abrev=row.abrev,
                nombre=row.nombre,
                codigo=row.codigo,
                precio=row.precio,
                operator=username,
                created_at=row.created_at,
            )
            for row, username in added
        ],
        nomen=[
            _practice(row)
            for row in nomen
            if normalize(str(row.get("Nombre") or "")) not in added_keys
        ],
    )


@router.post("", response_model=AddedPracticeOut, status_code=201)
async def add_practice(
    body: PracticeIn, request: Request, principal: ConfigAdmin
) -> AddedPracticeOut:
    """Add one practice. 409 `duplicate_name` when Nomen already has that
    name, written the same or spelled alike."""
    slug, tables = await _mock_tenant(request, principal)
    key = normalize(body.nombre)
    sound = spelling_key(body.nombre)
    for existing in await _nomen(tables, slug):
        name = str(existing.get("Nombre") or "")
        if normalize(name) == key or (sound and spelling_key(name) == sound):
            raise HTTPException(
                status_code=409, detail={"code": "duplicate_name", "existing": name}
            )
    row = MockNomenRow(
        tenant_id=principal.tenant_id,
        abrev=body.abrev.upper(),
        nombre=body.nombre,
        name_key=key,
        codigo=body.codigo,
        precio=body.precio,
        operator_id=principal.operator_id,
    )
    try:
        async with request.app.state.sessionmaker() as session, session.begin():
            await MockNomenRepository(session).add(row)
    except IntegrityError as exc:  # a concurrent add of the same name
        raise HTTPException(status_code=409, detail={"code": "duplicate_name"}) from exc
    tables.invalidate(slug)
    log.info(
        "admin.config.mock_practice_added",
        tenant=slug,
        abrev=row.abrev,
        nombre=row.nombre,
        operator=principal.username,
    )
    return AddedPracticeOut(
        id=row.id,
        abrev=row.abrev,
        nombre=row.nombre,
        codigo=row.codigo,
        precio=row.precio,
        operator=principal.username,
        created_at=row.created_at,
    )


@router.delete("/{practice_id}", status_code=204)
async def delete_practice(
    practice_id: uuid.UUID, request: Request, principal: ConfigAdmin
) -> Response:
    """Remove a practice added from the panel. The mock's own rows stay."""
    slug, tables = await _mock_tenant(request, principal)
    async with request.app.state.sessionmaker() as session, session.begin():
        deleted = await MockNomenRepository(session).delete(principal.tenant_id, practice_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="practice not found")
    tables.invalidate(slug)
    log.info(
        "admin.config.mock_practice_removed",
        tenant=slug,
        practice_id=str(practice_id),
        operator=principal.username,
    )
    return Response(status_code=204)
