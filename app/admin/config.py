"""Laboratory configuration in the operator panel (ADR 0067): the insurer
coverage list the bot answers from.

Every route needs a tenant-scoped cookie session; the break-glass bearer sees
every tenant and so edits none (AGENTS.md principle 6). Operators read; only
an `admin` writes. Writes carry the revision the panel was showing
(`base_revision`) and get 409 when the list moved meanwhile. A tenant with no
list yet has no coverage (the bot asks or hands off); its first list comes
from an import, never from a one-row manual edit.

Rules live in `app.services.coverage_admin`; this router adapts HTTP to them.
"""

import asyncio
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, Literal

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field, ValidationError, field_validator

from app.admin.router import AdminPrincipal, require_admin_token
from app.models import Operator, Tenant
from app.providers.knowledge import (
    COVERAGE_HEADER_ALIASES,
    CoverageEntry,
    KnowledgeUnavailable,
    OrderCharge,
    SheetAccessError,
    SheetFormatError,
    normalize,
    parse_coverage_rows,
    parse_sheet_url,
)
from app.repositories.agendas import AgendaRepository
from app.repositories.coverage import CoverageRepository, DuplicateInsurer
from app.repositories.practice_aliases import PracticeAliasRepository
from app.repositories.practice_prices import PracticePriceRepository
from app.repositories.practices import PracticeRepository
from app.services.coverage import chat_insurer
from app.services.coverage_admin import (
    FIELD_LABELS,
    Applied,
    EmptyCoverage,
    InsurerNotFound,
    RemovalsNeedConfirmation,
    RevisionConflict,
    apply_change,
    field_changes,
    findings,
    labwin_status,
)
from app.services.coverage_import import (
    MAX_ROWS,
    MAX_UPLOAD_BYTES,
    FileFormat,
    ImportFileError,
    ImportMode,
    combine,
    duplicate_names,
    export_xlsx,
    read_csv,
    read_xlsx,
)
from app.services.labwin_tables import TablesUnavailable
from app.services.practice_prices import pesos

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/admin/config", tags=["admin-config"])


async def require_tenant(
    principal: Annotated[AdminPrincipal, Depends(require_admin_token)],
) -> AdminPrincipal:
    if principal.tenant_id is None:
        raise HTTPException(status_code=403, detail="configuration needs an operator session")
    return principal


async def require_config_admin(
    principal: Annotated[AdminPrincipal, Depends(require_tenant)],
) -> AdminPrincipal:
    if principal.role != "admin":
        raise HTTPException(status_code=403, detail="only an admin edits configuration")
    return principal


TenantUser = Annotated[AdminPrincipal, Depends(require_tenant)]
ConfigAdmin = Annotated[AdminPrincipal, Depends(require_config_admin)]


# -- schemas ----------------------------------------------------------------------


class OrderChargeIn(BaseModel):
    concept: str = Field(min_length=1, max_length=60)
    amount: int = Field(gt=0, le=10_000_000)

    @field_validator("concept")
    @classmethod
    def _concept(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("concept is empty")
        return value


class CoverageEntryIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    acronym: str = Field(default="", max_length=64)
    # Quoted verbatim to the patient; only the outer whitespace is trimmed,
    # as the sheet import does.
    conditions_text: str = ""
    requires_authorization: bool = False
    order_validity_days: int | None = Field(default=None, ge=0, le=3650)
    accepts_photo_order: bool = True
    labwin_code: str = Field(default="", max_length=32)
    mutual_code: str = Field(default="", max_length=32)
    # ADR 0106. Absent (an older panel bundle) is none.
    order_charges: list[OrderChargeIn] = Field(default_factory=list, max_length=10)
    patient_notice: str = Field(default="", max_length=500)

    @field_validator(
        "name", "acronym", "conditions_text", "labwin_code", "mutual_code", "patient_notice"
    )
    @classmethod
    def _trim(cls, value: str) -> str:
        return value.strip()

    @field_validator("name")
    @classmethod
    def _named(cls, value: str) -> str:
        if not normalize(value):
            raise ValueError("name is empty")
        return value

    def to_entry(self) -> CoverageEntry:
        return CoverageEntry(**self.model_dump())


class CoverageEntryOut(BaseModel):
    key: str  # normalize(name): the row's identity in URLs
    name: str
    acronym: str
    conditions_text: str
    requires_authorization: bool
    order_validity_days: int | None
    accepts_photo_order: bool
    labwin_code: str
    mutual_code: str
    order_charges: list[OrderCharge]
    patient_notice: str
    # Of the effective code (LabWin, else Mutual):
    # ok | missing | unknown_code | unverified
    labwin_status: str


class SummaryOut(BaseModel):
    """How many rows each configuration page holds, for the panel's section nav (ADR 0082)."""

    coverage: int
    practices: int
    aliases: int
    # Every study on the particular price list, still-to-map ones included.
    prices: int


class CoverageListOut(BaseModel):
    # None: never imported — the bot has no coverage (asks or hands off).
    revision: int | None
    can_edit: bool
    labwin_checked: bool
    entries: list[CoverageEntryOut]


class FindingOut(BaseModel):
    level: str
    code: str
    name: str
    message: str


class WriteOut(BaseModel):
    # None on a dry run: nothing was saved.
    revision: int | None
    added: list[str]
    changed: list[str]
    removed: list[str]
    reordered: bool = False
    findings: list[FindingOut]
    # Set when the change removes too many insurers at once: send this exact
    # number back as `confirm_removals` to save it.
    confirm_removals_required: int | None = None


class EntryWriteIn(BaseModel):
    # The revision the panel showed; null only before the first import.
    base_revision: int | None
    entry: CoverageEntryIn


class RestoreIn(BaseModel):
    base_revision: int
    confirm_removals: int | None = None


class RevisionOut(BaseModel):
    id: int
    created_at: datetime
    source: str
    operator: str | None
    added: list[str]
    changed: list[str]
    removed: list[str]
    # The shared rows changed order (older revisions: False).
    reordered: bool = False


class RevisionDetailOut(RevisionOut):
    entries: list[CoverageEntryOut]


class MatchOut(BaseModel):
    # What the chat does (ADR 0078): unique: settles on `entries[0]`;
    # several: offers `entries` as a list to pick from (plus «Ninguna de
    # estas»); too_many: asks the patient to be more specific; none: says it
    # does not find it, asks for the credential's name, offers particular;
    # unavailable: coverage could not be read, it asks or hands off.
    result: str
    entries: list[str]


# -- helpers ----------------------------------------------------------------------


async def _tenant_slug(request: Request, tenant_id: uuid.UUID) -> str:
    async with request.app.state.sessionmaker() as session:
        tenant = await session.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="tenant not found")
    return tenant.slug


@dataclass(frozen=True)
class _CodeCheck:
    """What an insurer's LabWin code is checked against: LabWin's ObraSoc
    table (None when unreachable), and whether the laboratory needs a code at
    all — one without LabWin's API sends none (ADR 0100)."""

    rows: list[dict] | None
    needs_code: bool = True


def _needs_code(request: Request, tenant_slug: str) -> bool:
    tenant = getattr(request.app.state, "tenants", {}).get(tenant_slug)
    return tenant is None or tenant.has_labwin_api


async def _code_check(request: Request, tenant_slug: str) -> _CodeCheck:
    """LabWin's ObraSoc table (cached per tenant), or None when unreachable."""
    needs_code = _needs_code(request, tenant_slug)
    tables = getattr(request.app.state, "tables", None)
    if tables is None:
        return _CodeCheck(None, needs_code)
    try:
        return _CodeCheck((await tables.get(tenant_slug)).obrasoc, needs_code)
    except TablesUnavailable as exc:
        log.warning("admin.config.obrasoc_unavailable", tenant=tenant_slug, error=str(exc))
        return _CodeCheck(None, needs_code)


def _entry_out(entry: CoverageEntry, check: _CodeCheck) -> CoverageEntryOut:
    return CoverageEntryOut(
        key=normalize(entry.name),
        **entry.model_dump(),
        labwin_status=labwin_status(entry, check.rows, needs_code=check.needs_code),
    )


def _findings_out(applied: Applied, check: _CodeCheck) -> list[FindingOut]:
    return [
        FindingOut(**f.__dict__)
        for f in findings(applied.before, applied.after, check.rows, needs_code=check.needs_code)
    ]


def _revision_out(revision, username: str | None) -> RevisionOut:
    summary = revision.summary or {}
    return RevisionOut(
        id=revision.id,
        created_at=revision.created_at,
        source=revision.source,
        operator=username,
        added=summary.get("added", []),
        changed=summary.get("changed", []),
        removed=summary.get("removed", []),
        reordered=summary.get("reordered", False),
    )


class _DryRun(Exception):
    def __init__(self, applied: Applied):
        self.applied = applied


async def _run(
    request: Request, principal: AdminPrincipal, change, *, dry_run: bool, **kwargs
) -> tuple[Applied, list[dict] | None]:
    """Run one change through `apply_change`, mapping refusals to HTTP.

    `dry_run` runs the same change and rolls it back (the removal guard only
    reports): the panel shows the diff and findings for the admin to confirm
    before saving for real.
    """
    slug = await _tenant_slug(request, principal.tenant_id)
    # LabWin is read before the transaction: never hold the tenant lock on HTTP.
    check = await _code_check(request, slug)
    try:
        async with request.app.state.sessionmaker() as session, session.begin():
            applied: Applied = await apply_change(
                session,
                principal.tenant_id,
                change,
                operator_id=principal.operator_id,
                enforce_removal_guard=not dry_run,
                **kwargs,
            )
            if dry_run:
                raise _DryRun(applied)
            # A renamed insurer stays exempt from home-visit charges (ADR 0107).
            if kwargs.get("renamed"):
                await AgendaRepository(session).rename_exempt(
                    principal.tenant_id, kwargs["renamed"]
                )
    except _DryRun as preview:
        applied = preview.applied
    except RemovalsNeedConfirmation as exc:
        raise HTTPException(
            status_code=409, detail={"code": "confirm_removals", "count": exc.count}
        ) from exc
    except RevisionConflict as exc:
        raise HTTPException(
            status_code=409, detail={"code": "revision_conflict", "current": exc.current}
        ) from exc
    except DuplicateInsurer as exc:
        raise HTTPException(
            status_code=409, detail={"code": "duplicate_name", "names": exc.names}
        ) from exc
    except EmptyCoverage as exc:
        raise HTTPException(status_code=422, detail={"code": "empty_list"}) from exc
    except InsurerNotFound as exc:
        raise HTTPException(status_code=404, detail="insurer not found") from exc
    if not dry_run:
        log.info(
            "admin.config.coverage_saved",
            revision=applied.revision.id,
            source=applied.revision.source,
            operator=principal.username,
            summary=applied.revision.summary,
        )
    return applied, check


def _write_out(applied: Applied, check: _CodeCheck, *, dry_run: bool) -> WriteOut:
    summary = applied.revision.summary
    return WriteOut(
        revision=None if dry_run else applied.revision.id,
        added=summary["added"],
        changed=summary["changed"],
        removed=summary["removed"],
        reordered=summary["reordered"],
        findings=_findings_out(applied, check),
        confirm_removals_required=applied.confirm_removals_required,
    )


async def _write(
    request: Request, principal: AdminPrincipal, change, *, dry_run: bool, **kwargs
) -> WriteOut:
    applied, check = await _run(request, principal, change, dry_run=dry_run, **kwargs)
    return _write_out(applied, check, dry_run=dry_run)


def _require_imported(base_revision: int | None) -> None:
    """Manual edits start from an imported list (see module docstring)."""
    if base_revision is None:
        raise HTTPException(status_code=409, detail={"code": "not_imported"})


def _replace(
    entries: list[CoverageEntry], key: str, entry: CoverageEntry, keep: set[str] = frozenset()
) -> list[CoverageEntry]:
    """The list with `key`'s row replaced in place (its position is kept).
    The fields in `keep` stay as the row had them."""
    index = next((i for i, e in enumerate(entries) if normalize(e.name) == key), None)
    if index is None:
        raise InsurerNotFound(key)
    kept = {name: getattr(entries[index], name) for name in keep}
    return [*entries[:index], entry.model_copy(update=kept), *entries[index + 1 :]]


# Fields an older panel bundle does not send: absent keeps the row's (ADR 0106).
_ADDED_FIELDS = frozenset({"order_charges", "patient_notice"})


def _without(entries: list[CoverageEntry], key: str) -> list[CoverageEntry]:
    kept = [e for e in entries if normalize(e.name) != key]
    if len(kept) == len(entries):
        raise InsurerNotFound(key)
    return kept


# -- routes -----------------------------------------------------------------------


@router.get("/summary", response_model=SummaryOut)
async def config_summary(request: Request, principal: TenantUser) -> SummaryOut:
    async with request.app.state.sessionmaker() as session:
        return SummaryOut(
            coverage=await CoverageRepository(session).count(principal.tenant_id),
            practices=await PracticeRepository(session).count(principal.tenant_id),
            aliases=await PracticeAliasRepository(session).count(principal.tenant_id),
            prices=await PracticePriceRepository(session).count(principal.tenant_id),
        )


@router.get("/coverage", response_model=CoverageListOut)
async def list_coverage(request: Request, principal: TenantUser) -> CoverageListOut:
    slug = await _tenant_slug(request, principal.tenant_id)
    check = await _code_check(request, slug)
    async with request.app.state.sessionmaker() as session:
        repo = CoverageRepository(session)
        revision = await repo.current_revision_id(principal.tenant_id)
        entries = await repo.list_entries(principal.tenant_id)
    return CoverageListOut(
        revision=revision,
        can_edit=principal.role == "admin",
        labwin_checked=check.rows is not None,
        entries=[_entry_out(e, check) for e in entries],
    )


@router.post("/coverage/entries", response_model=WriteOut)
async def create_entry(
    body: EntryWriteIn, request: Request, principal: ConfigAdmin, dry_run: bool = False
) -> WriteOut:
    """Add one insurer. 409 `duplicate_name` when its normalized name exists."""
    _require_imported(body.base_revision)
    entry = body.entry.to_entry()
    return await _write(
        request,
        principal,
        lambda entries: [*entries, entry],
        dry_run=dry_run,
        base_revision=body.base_revision,
        source="manual",
    )


@router.put("/coverage/entries/{key:path}", response_model=WriteOut)
async def update_entry(
    key: str, body: EntryWriteIn, request: Request, principal: ConfigAdmin, dry_run: bool = False
) -> WriteOut:
    """Replace one insurer, renaming it when the name changes."""
    _require_imported(body.base_revision)
    entry = body.entry.to_entry()
    new_key = normalize(entry.name)
    keep = _ADDED_FIELDS - body.entry.model_fields_set
    return await _write(
        request,
        principal,
        lambda entries: _replace(entries, key, entry, keep),
        dry_run=dry_run,
        base_revision=body.base_revision,
        source="manual",
        renamed={new_key: key} if new_key != key else None,
    )


@router.delete("/coverage/entries/{key:path}", response_model=WriteOut)
async def delete_entry(
    key: str,
    request: Request,
    principal: ConfigAdmin,
    base_revision: int | None = None,
    dry_run: bool = False,
) -> WriteOut:
    """Remove one insurer: from now on the bot says the lab does not take it."""
    _require_imported(base_revision)
    return await _write(
        request,
        principal,
        lambda entries: _without(entries, key),
        dry_run=dry_run,
        base_revision=base_revision,
        source="manual",
    )


@router.get("/coverage/revisions", response_model=list[RevisionOut])
async def list_revisions(
    request: Request, principal: TenantUser, limit: int = Query(50, ge=1, le=200)
) -> list[RevisionOut]:
    async with request.app.state.sessionmaker() as session:
        rows = await CoverageRepository(session).list_revisions(principal.tenant_id, limit)
    return [_revision_out(revision, username) for revision, username in rows]


@router.get("/coverage/revisions/{revision_id}", response_model=RevisionDetailOut)
async def get_revision(
    revision_id: int, request: Request, principal: TenantUser
) -> RevisionDetailOut:
    async with request.app.state.sessionmaker() as session:
        repo = CoverageRepository(session)
        revision = await repo.get_revision(principal.tenant_id, revision_id)
        if revision is None:
            raise HTTPException(status_code=404, detail="revision not found")
        operator = (
            await session.get(Operator, revision.operator_id) if revision.operator_id else None
        )
    username = operator.username if operator is not None else None
    entries = [CoverageEntry(**item) for item in revision.snapshot]
    # A past version is not re-checked against LabWin.
    check = _CodeCheck(None, _needs_code(request, await _tenant_slug(request, principal.tenant_id)))
    return RevisionDetailOut(
        **_revision_out(revision, username).model_dump(),
        entries=[_entry_out(e, check) for e in entries],
    )


@router.post("/coverage/revisions/{revision_id}/restore", response_model=WriteOut)
async def restore_revision(
    revision_id: int,
    body: RestoreIn,
    request: Request,
    principal: ConfigAdmin,
    dry_run: bool = False,
) -> WriteOut:
    """Make a past version the current list, recorded as a new revision."""
    async with request.app.state.sessionmaker() as session:
        revision = await CoverageRepository(session).get_revision(principal.tenant_id, revision_id)
        if revision is None:
            raise HTTPException(status_code=404, detail="revision not found")
        snapshot = [CoverageEntry(**item) for item in revision.snapshot]
    return await _write(
        request,
        principal,
        lambda _entries: list(snapshot),
        dry_run=dry_run,
        confirm_removals=body.confirm_removals,
        base_revision=body.base_revision,
        source="rollback",
    )


@router.get("/coverage/match", response_model=MatchOut)
async def match_coverage(
    request: Request, principal: TenantUser, q: str = Query(..., min_length=1, max_length=200)
) -> MatchOut:
    """What the bot would do with an insurer written like this, against the
    list it reads right now."""
    slug = await _tenant_slug(request, principal.tenant_id)
    try:
        entries = await request.app.state.knowledge.coverage(slug)
    except KnowledgeUnavailable:
        return MatchOut(result="unavailable", entries=[])
    verdict = chat_insurer(entries, q)
    result = {"settled": "unique", "list": "several"}.get(verdict.kind, verdict.kind)
    return MatchOut(result=result, entries=[e.name for e in verdict.entries])


# -- import / export --------------------------------------------------------------


class FileInfoOut(BaseModel):
    source: str  # upload | sheet
    sheet_name: str | None
    header_row: int
    rows: int
    # Canonical fields the file has no column for: they keep current values.
    columns_missing: list[str]


class RowIssueOut(BaseModel):
    row: int
    name: str
    message: str


class FieldChangeOut(BaseModel):
    name: str
    field: str
    label: str
    before: str
    after: str


class ImportPreviewOut(BaseModel):
    # Send these back unchanged to apply.
    base_revision: int | None
    mode: ImportMode
    source: str
    entries: list[CoverageEntryIn]
    present_fields: list[str]
    file: FileInfoOut
    issues: list[RowIssueOut]
    added: list[str]
    changed: list[FieldChangeOut]
    removed: list[str]
    unchanged: int
    # Applying it changes the order of the insurers both lists share.
    reordered: bool
    findings: list[FindingOut]
    confirm_removals_required: int | None


class SheetImportIn(BaseModel):
    url: str = Field(min_length=1, max_length=2048)


class ImportApplyIn(BaseModel):
    base_revision: int | None
    mode: ImportMode
    source: Literal["upload", "sheet"]
    entries: list[CoverageEntryIn] = Field(min_length=1, max_length=MAX_ROWS)
    present_fields: list[str]
    confirm_removals: int | None = None

    @field_validator("present_fields")
    @classmethod
    def _known(cls, value: list[str]) -> list[str]:
        unknown = set(value) - set(CoverageEntry.model_fields)
        if unknown or "name" not in value:
            raise ValueError(f"bad present_fields: {sorted(unknown) or 'name missing'}")
        return value


class ImportInfoOut(BaseModel):
    # Share a Google Sheet with this address (reader) to import it by link.
    service_account_email: str | None
    max_upload_bytes: int


def _display(value: object) -> str:
    if isinstance(value, bool):
        return "Sí" if value else "No"
    if isinstance(value, list):
        return ", ".join(f"{c.concept} {pesos(c.amount)}" for c in value)
    return "" if value is None else str(value)


def _file_error(detail: str, status: int = 422) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": "bad_file", "message": detail})


async def _preview(
    request: Request,
    principal: AdminPrincipal,
    rows: list[list[str]],
    *,
    mode: ImportMode,
    source: str,
    sheet_name: str | None,
) -> ImportPreviewOut:
    try:
        parsed = parse_coverage_rows(rows)
    except SheetFormatError as exc:
        raise _file_error(
            "No se encontró una columna «Obra social» (o «Nombre») en las primeras filas."
        ) from exc
    if not parsed.entries:
        raise _file_error("El archivo no tiene ninguna obra social.")
    duplicates = duplicate_names(parsed.entries)
    if duplicates:
        raise _file_error(
            "Hay obras sociales repetidas (mismo nombre sin tildes ni mayúsculas): "
            + ", ".join(duplicates)
        )
    echoed: list[CoverageEntryIn] = []
    invalid: list[str] = []
    for entry in parsed.entries:
        try:
            echoed.append(CoverageEntryIn(**entry.model_dump()))
        except ValidationError as exc:
            field = exc.errors()[0]["loc"][0]
            invalid.append(f"{entry.name} ({FIELD_LABELS.get(str(field), field)})")
    if invalid:
        raise _file_error("Valores fuera de rango o demasiado largos: " + "; ".join(invalid))
    async with request.app.state.sessionmaker() as session:
        base_revision = await CoverageRepository(session).current_revision_id(principal.tenant_id)
    present = parsed.present_fields
    applied, check = await _run(
        request,
        principal,
        lambda current: combine(current, parsed.entries, present, mode),
        dry_run=True,
        base_revision=base_revision,
        source=source,
    )
    summary = applied.revision.summary
    return ImportPreviewOut(
        base_revision=base_revision,
        mode=mode,
        source=source,
        entries=echoed,
        present_fields=sorted(present),
        file=FileInfoOut(
            source=source,
            sheet_name=sheet_name,
            header_row=parsed.header_row,
            rows=len(parsed.entries),
            columns_missing=sorted(f for f in COVERAGE_HEADER_ALIASES if f not in present),
        ),
        issues=[RowIssueOut(**i.__dict__) for i in parsed.issues],
        added=summary["added"],
        changed=[
            FieldChangeOut(
                name=c.name,
                field=c.field,
                label=FIELD_LABELS[c.field],
                before=_display(c.before),
                after=_display(c.after),
            )
            for c in field_changes(applied.before, applied.after)
        ],
        removed=summary["removed"],
        unchanged=len(applied.after) - len(summary["added"]) - len(summary["changed"]),
        reordered=summary["reordered"],
        findings=_findings_out(applied, check),
        confirm_removals_required=applied.confirm_removals_required,
    )


@router.get("/coverage/import/info", response_model=ImportInfoOut)
async def import_info(request: Request, principal: TenantUser) -> ImportInfoOut:
    sheets = getattr(request.app.state, "sheets", None)
    return ImportInfoOut(
        service_account_email=sheets.service_account_email if sheets else None,
        max_upload_bytes=MAX_UPLOAD_BYTES,
    )


@router.post("/coverage/import/preview", response_model=ImportPreviewOut)
async def preview_upload(
    request: Request,
    principal: ConfigAdmin,
    format: FileFormat = Query(...),
    mode: ImportMode = Query("replace"),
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
            rows, sheet_name = await asyncio.to_thread(read_xlsx, data)
        else:
            rows, sheet_name = read_csv(data), None
    except ImportFileError as exc:
        raise _file_error(str(exc)) from exc
    return await _preview(
        request, principal, rows, mode=mode, source="upload", sheet_name=sheet_name
    )


@router.post("/coverage/import/preview-sheet", response_model=ImportPreviewOut)
async def preview_sheet(
    body: SheetImportIn,
    request: Request,
    principal: ConfigAdmin,
    mode: ImportMode = Query("replace"),
) -> ImportPreviewOut:
    sheets = getattr(request.app.state, "sheets", None)
    try:
        sheet_id, gid = parse_sheet_url(body.url)
    except ValueError as exc:
        raise _file_error("El link no es de una planilla de Google Sheets.") from exc
    if sheets is None or not sheets.service_account_email:
        raise _file_error("La lectura de Google Sheets no está configurada.", status=503)
    try:
        rows = await sheets.fetch_rows(sheet_id, gid)
    except SheetAccessError as exc:
        if exc.status_code == 403:
            message = (
                f"La planilla no está compartida con {sheets.service_account_email}. "
                "Compartila como lector y probá de nuevo."
            )
        else:
            message = "No se encontró la planilla (o la pestaña) del link."
        raise _file_error(message) from exc
    except KnowledgeUnavailable as exc:
        log.warning("admin.config.sheet_unreachable", error=str(exc))
        raise _file_error("No se pudo leer la planilla de Google.", status=502) from exc
    return await _preview(request, principal, rows, mode=mode, source="sheet", sheet_name=None)


@router.post("/coverage/import/apply", response_model=WriteOut)
async def apply_import(body: ImportApplyIn, request: Request, principal: ConfigAdmin) -> WriteOut:
    """Save a previewed import. The server recombines with the current list
    under the lock, so a list that moved since the preview is a 409."""
    incoming = [e.to_entry() for e in body.entries]
    duplicates = duplicate_names(incoming)
    if duplicates:
        raise HTTPException(status_code=409, detail={"code": "duplicate_name", "names": duplicates})
    present = set(body.present_fields)
    return await _write(
        request,
        principal,
        lambda current: combine(current, incoming, present, body.mode),
        dry_run=False,
        base_revision=body.base_revision,
        source=body.source,
        confirm_removals=body.confirm_removals,
    )


@router.get("/coverage/export.xlsx")
async def export_coverage(request: Request, principal: TenantUser) -> Response:
    """The current list with the headers the import reads back."""
    slug = await _tenant_slug(request, principal.tenant_id)
    async with request.app.state.sessionmaker() as session:
        entries = await CoverageRepository(session).list_entries(principal.tenant_id)
    filename = f"obras-sociales-{slug}-{date.today().isoformat()}.xlsx"
    return Response(
        content=export_xlsx(entries),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
