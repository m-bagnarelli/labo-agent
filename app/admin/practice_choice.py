"""The operator picks the practices a handed-off request is missing (ADR 0073).

`GET …/nomen` searches the Nomen the bot validates against (the practice
catalog in staging, LabWin's in production); `POST …/practices` applies one
or several practices per pending line — or removes the line («Quitar») — and
reopens the request
(`services.practice_resolution`). Any operator may also mark a choice
«usar siempre» (`practice_aliases`); the laboratory's admins see and delete
those under «Configuración → Prácticas».
"""

import uuid

import structlog
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.admin.router import AdminUser, _get_conversation_or_404, ensure_holder
from app.models import Tenant
from app.providers.knowledge import normalize
from app.repositories.conversations import ConversationRepository
from app.services.labwin_tables import LabwinTables, TablesUnavailable
from app.services.practice_resolution import CannotResolve, Choice, resolve_practices

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/admin/conversations", tags=["admin"])

MAX_RESULTS = 30


class NomenRowOut(BaseModel):
    abbreviation: str
    name: str


class ChoiceIn(BaseModel):
    as_written: str = Field(min_length=1, max_length=255)
    # One practice, or several for a study LabWin loads as several (ADR 0079).
    abrevs: list[str] = Field(min_length=1, max_length=20)


class ResolveIn(BaseModel):
    choices: list[ChoiceIn] = Field(default_factory=list, max_length=50)
    # The `as_written` of the lines to take off the request: they name no
    # study of their own («UROCULTIVO» over its parts).
    removed: list[str] = Field(default_factory=list, max_length=50)
    # The `as_written` of the choices to remember for good.
    remember: list[str] = Field(default_factory=list, max_length=50)


class ResolveOut(BaseModel):
    id: uuid.UUID
    state: str
    # now: the bot already answered · next_message: past WhatsApp's 24-hour
    # window, it answers when the patient writes again.
    resumes: str


async def nomen_for(request: Request, tenant_slug: str) -> list[dict]:
    """The Nomen the bot validates against; 503 when LabWin cannot be read."""
    tables: LabwinTables | None = getattr(request.app.state, "tables", None)
    if tables is None:
        raise HTTPException(status_code=503, detail="labwin unavailable")
    try:
        return (await tables.get(tenant_slug)).nomen
    except TablesUnavailable as exc:
        raise HTTPException(status_code=503, detail="labwin unavailable") from exc


async def _tenant_slug(session, tenant_id: uuid.UUID) -> str:
    tenant = await session.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="conversation not found")
    return tenant.slug


@router.get("/{conversation_id}/nomen", response_model=list[NomenRowOut])
async def search_nomen(
    conversation_id: uuid.UUID,
    request: Request,
    principal: AdminUser,
    q: str = Query(min_length=1, max_length=100),
) -> list[NomenRowOut]:
    """Nomen rows whose name or abbreviation contains `q` (accents and case
    aside), abbreviation matches first."""
    async with request.app.state.sessionmaker() as session:
        conversation = await _get_conversation_or_404(session, conversation_id, principal.tenant_id)
        slug = await _tenant_slug(session, conversation.tenant_id)
    return search_nomen_rows(await nomen_for(request, slug), q)


def search_nomen_rows(rows: list[dict], q: str) -> list[NomenRowOut]:
    """Nomen rows whose name or abbreviation contains `q` (accents and case
    aside), abbreviation matches first. Shared with «Configuración →
    Prácticas», where a study is remembered without a case (ADR 0079)."""
    needle = normalize(q)
    seen: set[str] = set()
    by_abbreviation: list[NomenRowOut] = []
    by_name: list[NomenRowOut] = []
    for row in rows:
        abrev = str(row.get("Abrev") or "").strip()
        name = str(row.get("Nombre") or "").strip()
        if not abrev or abrev in seen:
            continue
        if needle == normalize(abrev):
            by_abbreviation.append(NomenRowOut(abbreviation=abrev, name=name))
            seen.add(abrev)
        elif needle in normalize(name) or needle in normalize(abrev):
            by_name.append(NomenRowOut(abbreviation=abrev, name=name))
            seen.add(abrev)
    return (by_abbreviation + by_name)[:MAX_RESULTS]


@router.post("/{conversation_id}/practices", response_model=ResolveOut)
async def resolve_endpoint(
    conversation_id: uuid.UUID, body: ResolveIn, request: Request, principal: AdminUser
) -> ResolveOut:
    """One Nomen practice or a removal per pending line; the bot resumes the
    request. 409 unless the case is handed off for practices, every line is
    chosen from Nomen or removed, and a practice is left."""
    async with request.app.state.sessionmaker() as session:
        conversation = await _get_conversation_or_404(session, conversation_id, principal.tenant_id)
        slug = await _tenant_slug(session, conversation.tenant_id)
    # LabWin is read before the transaction: never hold the lock on HTTP.
    nomen = await nomen_for(request, slug)
    async with request.app.state.sessionmaker() as session, session.begin():
        await ConversationRepository(session).acquire_lock(conversation_id)
        conversation = await _get_conversation_or_404(session, conversation_id, principal.tenant_id)
        # Resuming the bot takes a taken conversation back: its holder's call (ADR 0085).
        await ensure_holder(session, conversation, principal)
        try:
            resumed = await resolve_practices(
                session,
                conversation,
                [Choice(as_written=c.as_written, abrevs=tuple(c.abrevs)) for c in body.choices],
                removed=set(body.removed),
                remember={r.strip() for r in body.remember},
                nomen=nomen,
                tenant_slug=slug,
                operator_id=principal.operator_id,
            )
        except CannotResolve as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
    tables: LabwinTables | None = getattr(request.app.state, "tables", None)
    if tables is not None:
        for target in resumed.remembered_in:
            tables.invalidate(target)
    log.info(
        "admin.practices_resolved",
        conversation_id=str(conversation_id),
        resumes=resumed.resumes,
        operator=principal.username,
    )
    return ResolveOut(id=conversation_id, state=resumed.state, resumes=resumed.resumes)
