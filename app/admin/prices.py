"""The laboratory's particular price list in the panel (ADR 0097).

Every operator reads the whole list, studies still to map included: the
study as the laboratory writes it, its practices named from the catalog, the
amount and whether the bot quotes it. The bot reads the same rows through the
tables cache (ADR 0096) and quotes only those with practices.
"""

from datetime import date
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import select

from app.admin.config import TenantUser
from app.models import PracticeRecord
from app.repositories.practice_prices import PracticePriceRepository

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


@router.get("", response_model=PriceListOut)
async def list_prices(request: Request, principal: TenantUser) -> PriceListOut:
    async with request.app.state.sessionmaker() as session:
        rows = await PracticePriceRepository(session).list_rows(principal.tenant_id)
        abbreviations = {a for r in rows for a in r.abbreviations}
        names: dict[str, str] = {}
        if abbreviations:
            result = await session.execute(
                select(PracticeRecord.abrev, PracticeRecord.nombre).where(
                    PracticeRecord.tenant_id == principal.tenant_id,
                    PracticeRecord.abrev.in_(abbreviations),
                )
            )
            names = dict(result.all())
    # A list is loaded whole, so its rows share a date and a file; the newest
    # stands for the list.
    newest = max(rows, key=lambda r: r.valid_from, default=None)
    return PriceListOut(
        can_edit=principal.role == "admin",
        valid_from=newest.valid_from if newest else None,
        source=newest.source if newest else None,
        rows=[
            PriceRowOut(
                written=r.written,
                key=r.name_key,
                practices=[
                    PricePracticeOut(abrev=a, nombre=names.get(a, "")) for a in r.abbreviations
                ],
                amount=r.amount,
                status="priced" if r.practices_key else "pending",
            )
            for r in rows
        ],
    )
