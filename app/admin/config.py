"""Laboratory configuration in the operator panel (ADR 0067): the insurer
coverage list the bot answers from.

Every route needs a tenant-scoped cookie session; the break-glass bearer sees
every tenant and so edits none (AGENTS.md principle 6). Operators read; only
an `admin` writes. Writes carry the revision the panel was showing
(`base_revision`) and get 409 when the list moved meanwhile. A tenant not yet
imported still answers from the Google Sheet, so manual edits are refused
until the first import: a one-row list would replace the whole sheet.

Rules live in `app.services.coverage_admin`; this router adapts HTTP to them.
"""

import uuid
from datetime import datetime
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, field_validator

from app.admin.router import AdminPrincipal, require_admin_token
from app.models import Operator, Tenant
from app.providers.knowledge import CoverageEntry, KnowledgeUnavailable, normalize
from app.repositories.coverage import CoverageRepository, DuplicateInsurer
from app.services.coverage import match_insurer
from app.services.coverage_admin import (
    Applied,
    EmptyCoverage,
    InsurerNotFound,
    RevisionConflict,
    apply_change,
    findings,
    labwin_status,
)
from app.services.labwin_tables import TablesUnavailable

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

    @field_validator("name", "acronym", "conditions_text", "labwin_code")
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
    # ok | missing | unknown_code | unverified
    labwin_status: str


class CoverageListOut(BaseModel):
    # None: never imported — the bot still reads the Google Sheet.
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
    findings: list[FindingOut]


class EntryWriteIn(BaseModel):
    # The revision the panel showed; null only before the first import.
    base_revision: int | None
    entry: CoverageEntryIn


class RestoreIn(BaseModel):
    base_revision: int


class RevisionOut(BaseModel):
    id: int
    created_at: datetime
    source: str
    operator: str | None
    added: list[str]
    changed: list[str]
    removed: list[str]


class RevisionDetailOut(RevisionOut):
    entries: list[CoverageEntryOut]


class MatchOut(BaseModel):
    # unique: the bot settles on `entries[0]`; several: it asks the patient to
    # specify; none: it says the lab does not take that insurer (ADR 0051);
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


async def _obrasoc_rows(request: Request, tenant_slug: str) -> list[dict] | None:
    """LabWin's ObraSoc table (cached per tenant), or None when unreachable."""
    tables = getattr(request.app.state, "tables", None)
    if tables is None:
        return None
    try:
        return (await tables.get(tenant_slug)).obrasoc
    except TablesUnavailable as exc:
        log.warning("admin.config.obrasoc_unavailable", tenant=tenant_slug, error=str(exc))
        return None


def _entry_out(entry: CoverageEntry, obrasoc_rows: list[dict] | None) -> CoverageEntryOut:
    return CoverageEntryOut(
        key=normalize(entry.name),
        **entry.model_dump(),
        labwin_status=labwin_status(entry, obrasoc_rows),
    )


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
    )


class _DryRun(Exception):
    def __init__(self, applied: Applied):
        self.applied = applied


async def _write(
    request: Request, principal: AdminPrincipal, change, *, dry_run: bool, **kwargs
) -> WriteOut:
    """Run one change through `apply_change` and review what it introduced.

    `dry_run` runs the same change and rolls it back: the panel shows the
    findings for the admin to confirm before saving for real.
    """
    slug = await _tenant_slug(request, principal.tenant_id)
    # LabWin is read before the transaction: never hold the tenant lock on HTTP.
    obrasoc = await _obrasoc_rows(request, slug)
    try:
        async with request.app.state.sessionmaker() as session, session.begin():
            applied: Applied = await apply_change(
                session,
                principal.tenant_id,
                change,
                operator_id=principal.operator_id,
                **kwargs,
            )
            if dry_run:
                raise _DryRun(applied)
    except _DryRun as preview:
        applied = preview.applied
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
    summary = applied.revision.summary
    if not dry_run:
        log.info(
            "admin.config.coverage_saved",
            revision=applied.revision.id,
            source=applied.revision.source,
            operator=principal.username,
            summary=summary,
        )
    return WriteOut(
        revision=None if dry_run else applied.revision.id,
        added=summary["added"],
        changed=summary["changed"],
        removed=summary["removed"],
        findings=[
            FindingOut(**f.__dict__) for f in findings(applied.before, applied.after, obrasoc)
        ],
    )


def _require_imported(base_revision: int | None) -> None:
    """Manual edits start from an imported list (see module docstring)."""
    if base_revision is None:
        raise HTTPException(status_code=409, detail={"code": "not_imported"})


def _without(entries: list[CoverageEntry], key: str) -> list[CoverageEntry]:
    kept = [e for e in entries if normalize(e.name) != key]
    if len(kept) == len(entries):
        raise InsurerNotFound(key)
    return kept


# -- routes -----------------------------------------------------------------------


@router.get("/coverage", response_model=CoverageListOut)
async def list_coverage(request: Request, principal: TenantUser) -> CoverageListOut:
    slug = await _tenant_slug(request, principal.tenant_id)
    obrasoc = await _obrasoc_rows(request, slug)
    async with request.app.state.sessionmaker() as session:
        repo = CoverageRepository(session)
        revision = await repo.current_revision_id(principal.tenant_id)
        entries = await repo.list_entries(principal.tenant_id)
    return CoverageListOut(
        revision=revision,
        can_edit=principal.role == "admin",
        labwin_checked=obrasoc is not None,
        entries=[_entry_out(e, obrasoc) for e in entries],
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
    return await _write(
        request,
        principal,
        lambda entries: [*_without(entries, key), entry],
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
    return RevisionDetailOut(
        **_revision_out(revision, username).model_dump(),
        # A past version is not re-checked against LabWin.
        entries=[_entry_out(e, None) for e in entries],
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
        base_revision=body.base_revision,
        source="rollback",
    )


@router.get("/coverage/match", response_model=MatchOut)
async def match_coverage(
    request: Request, principal: TenantUser, q: str = Query(..., min_length=1, max_length=200)
) -> MatchOut:
    """What the bot would do with an insurer written like this, against the
    list it reads right now (the sheet, for a tenant not yet imported)."""
    slug = await _tenant_slug(request, principal.tenant_id)
    try:
        entries = await request.app.state.knowledge.coverage(slug)
    except KnowledgeUnavailable:
        return MatchOut(result="unavailable", entries=[])
    match = match_insurer(entries, q)
    if match is None:
        return MatchOut(result="none", entries=[])
    if match.entry is not None:
        return MatchOut(result="unique", entries=[match.entry.name])
    return MatchOut(result="several", entries=[e.name for e in match.candidates])
