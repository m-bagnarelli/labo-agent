"""The mock LabWin's nomenclator, edited from the panel (ADR 0069).

Staging only: every route answers 404 unless this is not production *and* the
tenant's LabWin answers as `mock_labwin` (`LabwinTables.is_mock`, fails
closed). The mock itself is never written: changes live in Postgres
(`mock_nomen_rows`) and are applied to the Nomen the bot reads, so they
survive deploys of both services. Operators read; only an `admin` adds,
updates or deletes.

Every row of the list — the mock's own or added — can be updated or deleted.
Changing a mock row stores a correction for it; deleting one hides it.

A name the bot would read as an existing one — equal once normalized, or with
the same `spelling_key` (ADR 0068) — is refused: two rows under one key make
every misspelling of it ambiguous, and the bot would derive where it matched
before. An update that keeps the row's name is not checked (the mock already
has two rows sharing a name).
"""

import uuid

import structlog
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.exc import IntegrityError

from app.admin.config import ConfigAdmin, TenantUser, _tenant_slug
from app.admin.router import AdminPrincipal
from app.models import MockNomenRow
from app.providers.knowledge import normalize
from app.repositories.mock_nomen import (
    MOCK_KEY_PREFIX,
    EffectiveRow,
    MockNomenRepository,
    as_nomen_row,
    effective_nomen,
)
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
    # What update/delete address: `mock:…` for an untouched mock row, else an id.
    key: str
    # mock | edited | added
    source: str
    abrev: str
    nombre: str
    codigo: str
    precio: str


class MockNomenOut(BaseModel):
    can_edit: bool
    # The Nomen the bot reads, in order: mock rows (corrected in place), then
    # added practices.
    rows: list[PracticeOut]


async def _mock_tenant(request: Request, principal: AdminPrincipal) -> tuple[str, LabwinTables]:
    """The tenant slug and tables, or 404 when the nomenclator is not the mock's."""
    tables: LabwinTables | None = getattr(request.app.state, "tables", None)
    slug = await _tenant_slug(request, principal.tenant_id)
    if (
        request.app.state.settings.environment == "production"
        or tables is None
        or not await tables.is_mock(slug)
    ):
        raise HTTPException(status_code=404, detail="mock nomenclator not available")
    return slug, tables


async def _base(tables: LabwinTables, slug: str) -> list[dict]:
    try:
        return await tables.mock_base_nomen(slug)
    except TablesUnavailable as exc:
        raise HTTPException(status_code=503, detail="labwin unavailable") from exc


def _out(entry: EffectiveRow) -> PracticeOut:
    row = entry.row
    return PracticeOut(
        key=entry.key,
        source=entry.source,
        abrev=str(row.get("Abrev") or ""),
        nombre=str(row.get("Nombre") or ""),
        codigo=str(row.get("Codigo") or ""),
        precio=str(row.get("Precio") or ""),
    )


def _find(entries: list[EffectiveRow], key: str) -> EffectiveRow:
    entry = next((e for e in entries if e.key == key), None)
    if entry is None:
        raise HTTPException(status_code=404, detail="practice not found")
    return entry


def _refuse_clash(entries: list[EffectiveRow], nombre: str, *, except_key: str | None) -> None:
    """409 `duplicate_name` when another row reads as the same name."""
    key, sound = normalize(nombre), spelling_key(nombre)
    for entry in entries:
        if entry.key == except_key:
            continue
        name = str(entry.row.get("Nombre") or "")
        if normalize(name) == key or (sound and spelling_key(name) == sound):
            raise HTTPException(
                status_code=409, detail={"code": "duplicate_name", "existing": name}
            )


def _fill(row: MockNomenRow, abrev: str, nombre: str, codigo: str, precio: str) -> None:
    row.abrev = abrev.upper()
    row.nombre = nombre
    row.name_key = normalize(nombre)
    row.codigo = codigo
    row.precio = precio


def _fill_from(row: MockNomenRow, body: PracticeIn) -> None:
    _fill(row, body.abrev, body.nombre, body.codigo, body.precio)


async def _own_row(repo: MockNomenRepository, principal: AdminPrincipal, key: str) -> MockNomenRow:
    try:
        row_id = uuid.UUID(key)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="practice not found") from exc
    row = await repo.get(principal.tenant_id, row_id)
    if row is None:
        raise HTTPException(status_code=404, detail="practice not found")
    return row


@router.get("", response_model=MockNomenOut)
async def list_practices(request: Request, principal: TenantUser) -> MockNomenOut:
    slug, tables = await _mock_tenant(request, principal)
    base = await _base(tables, slug)
    async with request.app.state.sessionmaker() as session:
        rows = await MockNomenRepository(session).list_rows(principal.tenant_id)
    return MockNomenOut(
        can_edit=principal.role == "admin",
        rows=[_out(entry) for entry in effective_nomen(base, rows)],
    )


@router.post("", response_model=PracticeOut, status_code=201)
async def add_practice(body: PracticeIn, request: Request, principal: ConfigAdmin) -> PracticeOut:
    """Add a practice the mock does not have."""
    slug, tables = await _mock_tenant(request, principal)
    base = await _base(tables, slug)
    row = MockNomenRow(tenant_id=principal.tenant_id, operator_id=principal.operator_id)
    _fill_from(row, body)
    try:
        async with request.app.state.sessionmaker() as session, session.begin():
            repo = MockNomenRepository(session)
            entries = effective_nomen(base, await repo.list_rows(principal.tenant_id))
            _refuse_clash(entries, body.nombre, except_key=None)
            await repo.add(row)
    except IntegrityError as exc:  # a concurrent write of the same name
        raise HTTPException(status_code=409, detail={"code": "duplicate_name"}) from exc
    tables.invalidate(slug)
    log.info(
        "admin.config.mock_practice_added",
        tenant=slug,
        abrev=row.abrev,
        nombre=row.nombre,
        operator=principal.username,
    )
    return _out(EffectiveRow(str(row.id), "added", as_nomen_row(row)))


@router.put("/{key:path}", response_model=PracticeOut)
async def update_practice(
    key: str, body: PracticeIn, request: Request, principal: ConfigAdmin
) -> PracticeOut:
    """Update any row. A mock row gets a correction stored in its place."""
    slug, tables = await _mock_tenant(request, principal)
    base = await _base(tables, slug)
    try:
        async with request.app.state.sessionmaker() as session, session.begin():
            repo = MockNomenRepository(session)
            entries = effective_nomen(base, await repo.list_rows(principal.tenant_id))
            entry = _find(entries, key)
            if normalize(body.nombre) != normalize(str(entry.row.get("Nombre") or "")):
                _refuse_clash(entries, body.nombre, except_key=key)
            if entry.source == "mock":
                row = MockNomenRow(
                    tenant_id=principal.tenant_id,
                    replaces=key.removeprefix(MOCK_KEY_PREFIX),
                )
                _fill_from(row, body)
                row.operator_id = principal.operator_id
                await repo.add(row)
                source = "edited"
            else:
                row = await _own_row(repo, principal, key)
                _fill_from(row, body)
                row.operator_id = principal.operator_id
                await session.flush()
                source = entry.source
    except IntegrityError as exc:
        raise HTTPException(status_code=409, detail={"code": "duplicate_name"}) from exc
    tables.invalidate(slug)
    log.info(
        "admin.config.mock_practice_updated",
        tenant=slug,
        key=key,
        abrev=row.abrev,
        nombre=row.nombre,
        operator=principal.username,
    )
    return _out(EffectiveRow(str(row.id), source, as_nomen_row(row)))


@router.delete("/{key:path}", status_code=204)
async def delete_practice(key: str, request: Request, principal: ConfigAdmin) -> Response:
    """Delete any row: an added practice goes away, a mock row is hidden."""
    slug, tables = await _mock_tenant(request, principal)
    base = await _base(tables, slug)
    async with request.app.state.sessionmaker() as session, session.begin():
        repo = MockNomenRepository(session)
        entry = _find(effective_nomen(base, await repo.list_rows(principal.tenant_id)), key)
        if entry.source == "mock":
            row = MockNomenRow(
                tenant_id=principal.tenant_id,
                operator_id=principal.operator_id,
                replaces=key.removeprefix(MOCK_KEY_PREFIX),
                hidden=True,
            )
            # Kept for the record of what was hidden; never read by the bot.
            _fill(
                row,
                str(entry.row.get("Abrev") or "")[:16],
                str(entry.row.get("Nombre") or "")[:255],
                str(entry.row.get("Codigo") or "")[:32],
                str(entry.row.get("Precio") or "")[:32],
            )
            await repo.add(row)
        elif entry.source == "edited":
            row = await _own_row(repo, principal, key)
            row.hidden = True
            row.operator_id = principal.operator_id
        else:
            await repo.delete(principal.tenant_id, (await _own_row(repo, principal, key)).id)
    tables.invalidate(slug)
    log.info(
        "admin.config.mock_practice_deleted",
        tenant=slug,
        key=key,
        nombre=entry.row.get("Nombre"),
        operator=principal.username,
    )
    return Response(status_code=204)
