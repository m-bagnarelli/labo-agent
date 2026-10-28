"""The laboratory's preparation texts (ADR 0108).

Writes to one tenant's list are serialized by a transaction-scoped advisory
lock (`lock`): the rule that one practice belongs to at most one preparation
spans rows, so two admins saving at once must not both pass the check.
"""

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import StudyPreparation, Tenant
from app.services.study_preparation import Preparation

# pg_advisory_xact_lock class (coverage 67, catalog 71, agendas 107); 108 = ADR 0108.
_LOCK_CLASS = 108


class StudyPreparationRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def lock(self, tenant_id: uuid.UUID) -> None:
        key = int.from_bytes(tenant_id.bytes[:4], "big", signed=True)
        await self._session.execute(select(func.pg_advisory_xact_lock(_LOCK_CLASS, key)))

    async def by_slug(self, tenant_slug: str) -> dict[str, Preparation]:
        """Abbreviation → its preparation, what the closing reads. Pending
        rows (no practices) add nothing."""
        rows = await self._session.execute(
            select(StudyPreparation)
            .join(Tenant, Tenant.id == StudyPreparation.tenant_id)
            .where(Tenant.slug == tenant_slug)
        )
        out: dict[str, Preparation] = {}
        for row in rows.scalars().all():
            preparation = Preparation(row.title, row.body)
            for abbreviation in row.abbreviations:
                out[abbreviation] = preparation
        return out

    async def list_rows(self, tenant_id: uuid.UUID) -> list[StudyPreparation]:
        rows = await self._session.execute(
            select(StudyPreparation)
            .where(StudyPreparation.tenant_id == tenant_id)
            .order_by(StudyPreparation.title_key)
        )
        return list(rows.scalars().all())

    async def count(self, tenant_id: uuid.UUID) -> int:
        result = await self._session.execute(
            select(func.count())
            .select_from(StudyPreparation)
            .where(StudyPreparation.tenant_id == tenant_id)
        )
        return result.scalar_one()

    async def get(self, tenant_id: uuid.UUID, row_id: uuid.UUID) -> StudyPreparation | None:
        return await self._session.scalar(
            select(StudyPreparation).where(
                StudyPreparation.tenant_id == tenant_id, StudyPreparation.id == row_id
            )
        )

    async def by_title(self, tenant_id: uuid.UUID, title_key: str) -> StudyPreparation | None:
        return await self._session.scalar(
            select(StudyPreparation).where(
                StudyPreparation.tenant_id == tenant_id,
                StudyPreparation.title_key == title_key,
            )
        )

    async def holders(
        self, tenant_id: uuid.UUID, abbreviations: list[str], *, besides: uuid.UUID | None = None
    ) -> dict[str, str]:
        """Each of these abbreviations that another preparation already has → its title."""
        if not abbreviations:
            return {}
        stmt = select(StudyPreparation).where(
            StudyPreparation.tenant_id == tenant_id,
            StudyPreparation.abbreviations.overlap(abbreviations),
        )
        if besides is not None:
            stmt = stmt.where(StudyPreparation.id != besides)
        rows = (await self._session.execute(stmt)).scalars().all()
        return {a: row.title for row in rows for a in row.abbreviations if a in abbreviations}
