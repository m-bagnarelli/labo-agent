"""The laboratory's particular price list (ADR 0096)."""

import uuid
from datetime import date

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PracticePrice, Tenant
from app.providers.knowledge import normalize
from app.services.practice_prices import ParticularPrice, prices_key


class PracticePriceRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def by_slug(self, tenant_slug: str) -> dict[str, ParticularPrice]:
        """`prices_key` → price, what the price lookup reads. Studies still
        to map are left out: the bot never quotes them."""
        rows = await self._session.execute(
            select(PracticePrice)
            .join(Tenant, Tenant.id == PracticePrice.tenant_id)
            .where(Tenant.slug == tenant_slug, PracticePrice.practices_key.is_not(None))
        )
        return {
            r.practices_key: ParticularPrice(r.written, r.amount, r.valid_from)
            for r in rows.scalars().all()
        }

    async def list_rows(self, tenant_id: uuid.UUID) -> list[PracticePrice]:
        """The whole list, studies still to map included, for the panel."""
        rows = await self._session.execute(
            select(PracticePrice)
            .where(PracticePrice.tenant_id == tenant_id)
            .order_by(PracticePrice.name_key)
        )
        return list(rows.scalars().all())

    async def count(self, tenant_id: uuid.UUID) -> int:
        result = await self._session.execute(
            select(func.count())
            .select_from(PracticePrice)
            .where(PracticePrice.tenant_id == tenant_id)
        )
        return result.scalar_one()

    async def get(self, tenant_id: uuid.UUID, name_key: str) -> PracticePrice | None:
        return await self._session.scalar(
            select(PracticePrice).where(
                PracticePrice.tenant_id == tenant_id, PracticePrice.name_key == name_key
            )
        )

    async def holder(self, tenant_id: uuid.UUID, practices_key: str) -> PracticePrice | None:
        """The row that prices this exact set of practices, if any."""
        return await self._session.scalar(
            select(PracticePrice).where(
                PracticePrice.tenant_id == tenant_id,
                PracticePrice.practices_key == practices_key,
            )
        )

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
        abbreviations, amount), names and keys already unique; a row with no
        abbreviations is a study still to map."""
        await self._session.execute(
            delete(PracticePrice).where(PracticePrice.tenant_id == tenant_id)
        )
        self._session.add_all(
            PracticePrice(
                tenant_id=tenant_id,
                written=written,
                name_key=normalize(written),
                abbreviations=abbreviations,
                practices_key=prices_key(abbreviations) or None,
                amount=amount,
                valid_from=valid_from,
                source=source,
            )
            for written, abbreviations, amount in rows
        )
        await self._session.flush()
