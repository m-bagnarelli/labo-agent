"""The laboratory's particular price list (ADR 0096)."""

import uuid
from datetime import date

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PracticePrice, Tenant
from app.services.practice_prices import ParticularPrice, prices_key


class PracticePriceRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def by_slug(self, tenant_slug: str) -> dict[str, ParticularPrice]:
        """`prices_key` → price, what the price lookup reads."""
        rows = await self._session.execute(
            select(PracticePrice)
            .join(Tenant, Tenant.id == PracticePrice.tenant_id)
            .where(Tenant.slug == tenant_slug)
        )
        return {
            r.practices_key: ParticularPrice(r.written, r.amount, r.valid_from)
            for r in rows.scalars().all()
        }

    async def replace_all(
        self,
        tenant_id: uuid.UUID,
        rows: list[tuple[str, list[str], int]],
        *,
        valid_from: date,
        source: str,
    ) -> None:
        """The new list replaces the old one whole: a study the laboratory
        dropped from its list has no price anymore. Rows are (written,
        abbreviations, amount), keys already unique."""
        await self._session.execute(
            delete(PracticePrice).where(PracticePrice.tenant_id == tenant_id)
        )
        self._session.add_all(
            PracticePrice(
                tenant_id=tenant_id,
                written=written,
                abbreviations=abbreviations,
                practices_key=prices_key(abbreviations),
                amount=amount,
                valid_from=valid_from,
                source=source,
            )
            for written, abbreviations, amount in rows
        )
        await self._session.flush()
