"""The laboratory's practice catalog in the panel (ADR 0071).

Operators read; only an `admin` adds, updates, deletes or imports. The first
list comes from an import, never from a one-row add (as coverage, ADR 0067). An import
replaces the whole catalog with LabWin's «Listado de Nomenclador base» (csv or
xlsx), after a preview of what it adds, changes and removes. A practice's
identity is its abbreviation exactly as LabWin writes it (case included).

«Sinónimos» (was «Nombres recordados») lists the studies remembered for good,
each with its practices (ADR 0073/0079); an `admin` adds one without a case
(«UROCULTIVO» → RDC + TIP + ATB) or removes it.

Every write drops the tenant's cached LabWin tables: outside production, with
the mock LabWin, the catalog is the Nomen the bot reads (`LabwinTables`).
"""

import asyncio
import uuid
from datetime import datetime

import structlog
from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.admin.config import ConfigAdmin, TenantUser, _tenant_slug
from app.admin.practice_choice import NomenRowOut, nomen_for, search_nomen_rows
from app.models import Operator, PracticeRecord
from app.providers.knowledge import SheetFormatError
from app.repositories.practice_aliases import PracticeAliasRepository
from app.repositories.practices import PracticeRepository, fill, to_entry
from app.services.coverage_import import (
    MAX_ROWS,
    MAX_UPLOAD_BYTES,
    FileFormat,
    ImportFileError,
    read_csv,
    read_xlsx,
)
from app.services.gates import alias_key
from app.services.labwin_tables import LabwinTables
from app.services.practice_catalog import (
    PRACTICE_HEADER_ALIASES,
    PracticeEntry,
    diff,
    duplicate_abbreviations,
    parse_practice_rows,
)
from app.services.practice_resolution import CannotResolve, practices_in_nomen

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/admin/config/practices", tags=["admin-config"])
# «Usar siempre esta» choices made from the dossier (ADR 0073).
aliases_router = APIRouter(prefix="/admin/config/practice-aliases", tags=["admin-config"])


class AliasPracticeOut(BaseModel):
    abrev: str
    nombre: str


class AliasOut(BaseModel):
    id: uuid.UUID
    written: str
    # One practice, or several for a study LabWin loads as several (ADR 0079).
    practices: list[AliasPracticeOut]
    # The practices the order must also ask for, any of them, named from the
    # catalog when it has them; null: always (ADR 0091).
    requires_any: list[AliasPracticeOut] | None = None
    operator: str | None
    created_at: datetime


class AliasIn(BaseModel):
    written: str = Field(min_length=1, max_length=255)
    abrevs: list[str] = Field(min_length=1, max_length=20)
    # Only when the same order also asks for one of these (ADR 0091); empty or
    # absent: always.
    requires_any: list[str] | None = Field(default=None, max_length=20)


class AliasListOut(BaseModel):
    can_edit: bool
    rows: list[AliasOut]


class CatalogOut(BaseModel):
    can_edit: bool
    rows: list[PracticeEntry]


class RowIssueOut(BaseModel):
    row: int
    name: str
    message: str


class PracticeRef(BaseModel):
    abrev: str
    nombre: str


class ImportPreviewOut(BaseModel):
    # Send `entries` back unchanged to apply.
    entries: list[PracticeEntry]
    header_row: int
    rows: int
    retired: int
    issues: list[RowIssueOut]
    added: list[PracticeRef]
    changed: list[PracticeRef]
    removed: list[PracticeRef]
    unchanged: int


class ImportApplyIn(BaseModel):
    entries: list[PracticeEntry] = Field(min_length=1, max_length=MAX_ROWS)


class ImportApplyOut(BaseModel):
    added: int
    changed: int
    removed: int
    total: int


def _file_error(detail: str, status: int = 422) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": "bad_file", "message": detail})


def _duplicate_error(abbreviations: list[str]) -> HTTPException:
    return HTTPException(
        status_code=409, detail={"code": "duplicate_abbreviation", "names": abbreviations}
    )


async def _invalidate(request: Request, slug: str) -> None:
    tables: LabwinTables | None = getattr(request.app.state, "tables", None)
    if tables is not None:
        tables.invalidate(slug)


@router.get("", response_model=CatalogOut)
async def list_practices(request: Request, principal: TenantUser) -> CatalogOut:
    async with request.app.state.sessionmaker() as session:
        records = await PracticeRepository(session).list_records(principal.tenant_id)
    return CatalogOut(can_edit=principal.role == "admin", rows=[to_entry(r) for r in records])


@router.post("", response_model=PracticeEntry, status_code=201)
async def add_practice(
    body: PracticeEntry, request: Request, principal: ConfigAdmin
) -> PracticeEntry:
    slug = await _tenant_slug(request, principal.tenant_id)
    try:
        async with request.app.state.sessionmaker() as session, session.begin():
            repo = PracticeRepository(session)
            await repo.lock(principal.tenant_id)
            if not await repo.list_records(principal.tenant_id):
                # Outside production a non-empty catalog *is* the Nomen: one
                # hand-added row would replace the mock's whole list.
                raise HTTPException(status_code=409, detail={"code": "not_imported"})
            if await repo.get(principal.tenant_id, body.abrev) is not None:
                raise _duplicate_error([body.abrev])
            record = PracticeRecord(
                tenant_id=principal.tenant_id,
                position=await repo.next_position(principal.tenant_id),
            )
            fill(record, body)
            await repo.add(record)
    except IntegrityError as exc:
        raise _duplicate_error([body.abrev]) from exc
    await _invalidate(request, slug)
    log.info(
        "admin.config.practice_added", tenant=slug, abrev=body.abrev, operator=principal.username
    )
    return body


@router.put("/{abrev:path}", response_model=PracticeEntry)
async def update_practice(
    abrev: str, body: PracticeEntry, request: Request, principal: ConfigAdmin
) -> PracticeEntry:
    slug = await _tenant_slug(request, principal.tenant_id)
    try:
        async with request.app.state.sessionmaker() as session, session.begin():
            repo = PracticeRepository(session)
            await repo.lock(principal.tenant_id)
            record = await repo.get(principal.tenant_id, abrev)
            if record is None:
                raise HTTPException(status_code=404, detail="practice not found")
            if body.abrev != abrev and await repo.get(principal.tenant_id, body.abrev):
                raise _duplicate_error([body.abrev])
            if "not_done" not in body.model_fields_set:
                # A client that does not send the mark (an older panel, a
                # script) leaves it as it was (ADR 0103).
                body = body.model_copy(update={"not_done": record.not_done})
            fill(record, body)
            await session.flush()
    except IntegrityError as exc:
        raise _duplicate_error([body.abrev]) from exc
    await _invalidate(request, slug)
    log.info(
        "admin.config.practice_updated",
        tenant=slug,
        abrev=abrev,
        new_abrev=body.abrev,
        operator=principal.username,
    )
    return body


@router.delete("/{abrev:path}", status_code=204)
async def delete_practice(abrev: str, request: Request, principal: ConfigAdmin) -> Response:
    slug = await _tenant_slug(request, principal.tenant_id)
    async with request.app.state.sessionmaker() as session, session.begin():
        repo = PracticeRepository(session)
        await repo.lock(principal.tenant_id)
        if not await repo.delete(principal.tenant_id, abrev):
            raise HTTPException(status_code=404, detail="practice not found")
    await _invalidate(request, slug)
    log.info("admin.config.practice_deleted", tenant=slug, abrev=abrev, operator=principal.username)
    return Response(status_code=204)


def _refs(abbreviations: list[str], by_abrev: dict[str, PracticeEntry]) -> list[PracticeRef]:
    return [PracticeRef(abrev=a, nombre=by_abrev[a].nombre) for a in abbreviations]


@router.post("/import/preview", response_model=ImportPreviewOut)
async def preview_import(
    request: Request, principal: ConfigAdmin, format: FileFormat = Query(...)
) -> ImportPreviewOut:
    """The file is the raw request body (no multipart dependency)."""
    data = await request.body()
    if not data:
        raise _file_error("El archivo está vacío.")
    if len(data) > MAX_UPLOAD_BYTES:
        raise _file_error("El archivo supera los 5 MB.", status=413)
    try:
        if format == "xlsx":
            # openpyxl is CPU-bound: off the event loop.
            rows, _sheet = await asyncio.to_thread(
                read_xlsx,
                data,
                PRACTICE_HEADER_ALIASES,
                "abrev",
                "Ninguna hoja del Excel tiene una columna «Abreviación» en sus primeras filas.",
            )
        else:
            rows = read_csv(data)
        parsed = parse_practice_rows(rows)
    except ImportFileError as exc:
        raise _file_error(str(exc)) from exc
    except SheetFormatError as exc:
        raise _file_error(
            "No se encontraron las columnas «Abreviación» y «Denominación» en las primeras filas."
        ) from exc
    if not parsed.entries:
        raise _file_error("El archivo no tiene ninguna práctica.")
    duplicates = duplicate_abbreviations(parsed.entries)
    if duplicates:
        raise _file_error(
            "Hay abreviaturas repetidas (exactamente iguales): " + ", ".join(duplicates)
        )
    async with request.app.state.sessionmaker() as session:
        records = await PracticeRepository(session).list_records(principal.tenant_id)
    current = [to_entry(r) for r in records]
    changes = diff(current, parsed.entries)
    incoming = {e.abrev: e for e in parsed.entries}
    before = {e.abrev: e for e in current}
    return ImportPreviewOut(
        entries=parsed.entries,
        header_row=parsed.header_row,
        rows=len(parsed.entries),
        retired=parsed.retired,
        issues=[RowIssueOut(**i.__dict__) for i in parsed.issues],
        added=_refs(changes.added, incoming),
        changed=_refs(changes.changed, incoming),
        removed=_refs(changes.removed, before),
        unchanged=changes.unchanged,
    )


@router.post("/import/apply", response_model=ImportApplyOut)
async def apply_import(
    body: ImportApplyIn, request: Request, principal: ConfigAdmin
) -> ImportApplyOut:
    """Replace the catalog with a previewed import."""
    duplicates = duplicate_abbreviations(body.entries)
    if duplicates:
        raise _duplicate_error(duplicates)
    slug = await _tenant_slug(request, principal.tenant_id)
    async with request.app.state.sessionmaker() as session, session.begin():
        repo = PracticeRepository(session)
        await repo.lock(principal.tenant_id)
        current = [to_entry(r) for r in await repo.list_records(principal.tenant_id)]
        changes = diff(current, body.entries)
        await repo.replace_all(principal.tenant_id, body.entries)
    await _invalidate(request, slug)
    log.info(
        "admin.config.practices_imported",
        tenant=slug,
        total=len(body.entries),
        added=len(changes.added),
        changed=len(changes.changed),
        removed=len(changes.removed),
        operator=principal.username,
    )
    return ImportApplyOut(
        added=len(changes.added),
        changed=len(changes.changed),
        removed=len(changes.removed),
        total=len(body.entries),
    )


@aliases_router.get("", response_model=AliasListOut)
async def list_aliases(request: Request, principal: TenantUser) -> AliasListOut:
    async with request.app.state.sessionmaker() as session:
        aliases = await PracticeAliasRepository(session).list_aliases(principal.tenant_id)
        operator_ids = {a.operator_id for a in aliases if a.operator_id}
        catalog: dict[str, str] = {}
        if any(a.requires_any for a in aliases):
            slug = await _tenant_slug(request, principal.tenant_id)
            catalog = {
                e.abrev: e.nombre for e in await PracticeRepository(session).list_by_slug(slug)
            }
        names = {}
        if operator_ids:
            rows = await session.execute(
                select(Operator.id, Operator.username).where(Operator.id.in_(operator_ids))
            )
            names = dict(rows.all())
    return AliasListOut(
        can_edit=principal.role == "admin",
        rows=[
            AliasOut(
                id=a.id,
                written=a.written,
                practices=[
                    AliasPracticeOut(
                        abrev=str(p.get("abrev") or ""), nombre=str(p.get("nombre") or "")
                    )
                    for p in a.practices or []
                ],
                requires_any=[
                    AliasPracticeOut(abrev=str(x), nombre=catalog.get(str(x), ""))
                    for x in a.requires_any
                ]
                if a.requires_any
                else None,
                operator=names.get(a.operator_id),
                created_at=a.created_at,
            )
            for a in aliases
        ],
    )


@aliases_router.get("/nomen", response_model=list[NomenRowOut])
async def search_alias_nomen(
    request: Request, principal: ConfigAdmin, q: str = Query(min_length=1, max_length=100)
) -> list[NomenRowOut]:
    """The Nomen the bot matches against, to pick a study's practices."""
    slug = await _tenant_slug(request, principal.tenant_id)
    return search_nomen_rows(await nomen_for(request, slug), q)


@aliases_router.post("", status_code=204)
async def add_alias(body: AliasIn, request: Request, principal: ConfigAdmin) -> Response:
    """Remember a study without waiting for a case (ADR 0079): «UROCULTIVO» →
    RDC + TIP + ATB, optionally only next to other practices of the same order
    («TG» → TGL when it asks for COL, HDR, HDL or LDL: ADR 0091). Replaces what
    the same study was remembered as, condition included, in every laboratory
    that can hold it (synonyms are global, ADR 0079 amendment). 409 when an
    abbreviation is not in this laboratory's Nomen."""
    slug = await _tenant_slug(request, principal.tenant_id)
    written = body.written.strip()
    if not alias_key(written):
        raise HTTPException(status_code=422, detail="study name is empty")
    # LabWin is read before the transaction: never hold a lock on HTTP.
    nomen = await nomen_for(request, slug)
    try:
        rows = practices_in_nomen(body.abrevs, nomen)
        wanted = [a for a in body.requires_any or [] if a.strip()]
        required = practices_in_nomen(wanted, nomen) if wanted else []
    except CannotResolve as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    async with request.app.state.sessionmaker() as session, session.begin():
        slugs = await PracticeAliasRepository(session).remember_everywhere(
            principal.tenant_id,
            written,
            [(str(r["Abrev"]).strip(), str(r.get("Nombre") or "")) for r in rows],
            principal.operator_id,
            [str(r["Abrev"]).strip() for r in required] or None,
        )
    for target in slugs:
        await _invalidate(request, target)
    log.info(
        "admin.config.practice_alias_added",
        tenant=slug,
        laboratories=slugs,
        practices=len(rows),
        conditional=bool(required),
        operator=principal.username,
    )
    return Response(status_code=204)


@aliases_router.delete("/{alias_id}", status_code=204)
async def delete_alias(alias_id: uuid.UUID, request: Request, principal: ConfigAdmin) -> Response:
    """Forget a study in every laboratory that has it (synonyms are global)."""
    slug = await _tenant_slug(request, principal.tenant_id)
    async with request.app.state.sessionmaker() as session, session.begin():
        slugs = await PracticeAliasRepository(session).delete_everywhere(
            principal.tenant_id, alias_id
        )
    if slugs is None:
        raise HTTPException(status_code=404, detail="alias not found")
    for target in slugs:
        await _invalidate(request, target)
    log.info(
        "admin.config.practice_alias_deleted",
        tenant=slug,
        laboratories=slugs,
        operator=principal.username,
    )
    return Response(status_code=204)
