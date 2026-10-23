"""The laboratory's particular price list in the panel (ADR 0097).

Every operator reads the whole list, studies still to map included: the
study as the laboratory writes it, its practices named from the catalog, the
amount and whether the bot quotes it. The bot reads the same rows through the
tables cache (ADR 0096) and quotes only those with practices.

Only an `admin` edits a study's price and practices; a study with no
practices is still to map. Practices are checked against the laboratory's
practice catalog, as `scripts.seed_practice_prices` does: it is in Postgres,
so editing works for a laboratory without LabWin's API. Studies are neither added nor removed here: a new
list from the laboratory goes through `scripts.seed_practice_prices`. There is
no history. Every edit drops the tenant's cached LabWin tables, so the bot
quotes the new price at once.
"""

import uuid
from datetime import date
from typing import Literal

import structlog
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin.config import ConfigAdmin, TenantUser, _tenant_slug
from app.admin.practice_choice import NomenRowOut, search_nomen_rows
from app.admin.practices import _invalidate
from app.models import PracticePrice, PracticeRecord
from app.repositories.practice_prices import PracticePriceRepository
from app.services.practice_prices import prices_key
from app.services.practice_resolution import CannotResolve, practices_in_nomen

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/admin/config/prices", tags=["admin-config"])


class PricePracticeOut(BaseModel):
    abrev: str
    # Empty when the catalog no longer has the abbreviation.
    nombre: str


class PriceRowOut(BaseModel):
    written: str
    # normalize(written): the row's identity.
    key: str
    # One practice, several the list charges together, or none yet.
    practices: list[PricePracticeOut]
    amount: int
    # priced: the bot quotes it; pending: the laboratory has not confirmed
    # its practices, the bot sends the question to the front desk.
    status: Literal["priced", "pending"]


class PriceListOut(BaseModel):
    can_edit: bool
    # The list's date and file; null before any list is loaded.
    valid_from: date | None
    source: str | None
    rows: list[PriceRowOut]


class PriceIn(BaseModel):
    # Whole pesos, as the list writes them.
    amount: int = Field(gt=0, le=100_000_000)
    # Nomen abbreviations, exact case; empty: still to map (never quoted).
    abrevs: list[str] = Field(default_factory=list, max_length=20)


async def _catalog_names(
    session: AsyncSession, tenant_id: uuid.UUID, abbreviations: set[str]
) -> dict[str, str]:
    if not abbreviations:
        return {}
    result = await session.execute(
        select(PracticeRecord.abrev, PracticeRecord.nombre).where(
            PracticeRecord.tenant_id == tenant_id,
            PracticeRecord.abrev.in_(abbreviations),
        )
    )
    return dict(result.all())


async def _catalog_rows(session: AsyncSession, tenant_id: uuid.UUID) -> list[dict]:
    """The practice catalog shaped as Nomen rows, for the shared search and checks."""
    result = await session.execute(
        select(PracticeRecord.abrev, PracticeRecord.nombre).where(
            PracticeRecord.tenant_id == tenant_id
        )
    )
    return [{"Abrev": abrev, "Nombre": nombre} for abrev, nombre in result.all()]


def _row_out(row: PracticePrice, names: dict[str, str]) -> PriceRowOut:
    return PriceRowOut(
        written=row.written,
        key=row.name_key,
        practices=[PricePracticeOut(abrev=a, nombre=names.get(a, "")) for a in row.abbreviations],
        amount=row.amount,
        status="priced" if row.practices_key else "pending",
    )


@router.get("", response_model=PriceListOut)
async def list_prices(request: Request, principal: TenantUser) -> PriceListOut:
    async with request.app.state.sessionmaker() as session:
        rows = await PracticePriceRepository(session).list_rows(principal.tenant_id)
        names = await _catalog_names(
            session, principal.tenant_id, {a for r in rows for a in r.abbreviations}
        )
    # A list is loaded whole, so its rows share a date and a file; the newest
    # stands for the list.
    newest = max(rows, key=lambda r: r.valid_from, default=None)
    return PriceListOut(
        can_edit=principal.role == "admin",
        valid_from=newest.valid_from if newest else None,
        source=newest.source if newest else None,
        rows=[_row_out(r, names) for r in rows],
    )


@router.get("/practices", response_model=list[NomenRowOut])
async def search_practices(
    request: Request, principal: ConfigAdmin, q: str = Query(min_length=1, max_length=100)
) -> list[NomenRowOut]:
    """The laboratory's practices, to pick a study's practices."""
    async with request.app.state.sessionmaker() as session:
        return search_nomen_rows(await _catalog_rows(session, principal.tenant_id), q)


@router.put("/{key:path}", response_model=PriceRowOut)
async def update_price(
    key: str, body: PriceIn, request: Request, principal: ConfigAdmin
) -> PriceRowOut:
    """Set a study's price and practices. 409 `unknown_practice` when an
    abbreviation is not in the laboratory's practice catalog; 409 `practices_taken`
    with the other study's name when another study already prices exactly
    these practices (one set, one price: ADR 0096)."""
    slug = await _tenant_slug(request, principal.tenant_id)
    try:
        async with request.app.state.sessionmaker() as session, session.begin():
            repo = PracticePriceRepository(session)
            row = await repo.get(principal.tenant_id, key)
            if row is None:
                raise HTTPException(status_code=404, detail="price not found")
            abbreviations: list[str] = []
            if any(a.strip() for a in body.abrevs):
                catalog = await _catalog_rows(session, principal.tenant_id)
                try:
                    found = practices_in_nomen(body.abrevs, catalog)
                except CannotResolve as exc:
                    raise HTTPException(
                        status_code=409,
                        detail={"code": "unknown_practice", "message": str(exc)},
                    ) from exc
                abbreviations = [str(r["Abrev"]) for r in found]
            practices = prices_key(abbreviations) or None
            if practices:
                other = await repo.holder(principal.tenant_id, practices)
                if other is not None and other.id != row.id:
                    raise HTTPException(
                        status_code=409,
                        detail={"code": "practices_taken", "name": other.written.strip()},
                    )
            before = (row.amount, list(row.abbreviations))
            row.amount = body.amount
            row.abbreviations = abbreviations
            row.practices_key = practices
            await session.flush()
            names = await _catalog_names(session, principal.tenant_id, set(abbreviations))
            out = _row_out(row, names)
    except IntegrityError as exc:
        # Another admin gave the same practices to another study meanwhile.
        raise HTTPException(status_code=409, detail={"code": "practices_taken"}) from exc
    await _invalidate(request, slug)
    log.info(
        "admin.config.price_updated",
        tenant=slug,
        study=key,
        amount_before=before[0],
        amount=body.amount,
        practices_before=before[1],
        practices=abbreviations,
        operator=principal.username,
    )
    return out
