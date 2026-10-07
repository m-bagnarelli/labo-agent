"""Studies remembered for good: «usar siempre esta» or added from the panel,
each resolved to one Nomen practice or several (ADR 0073/0079)."""

import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PracticeAlias, Tenant
from app.services.gates import spelling_key


class PracticeAliasRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def count(self, tenant_id: uuid.UUID) -> int:
        result = await self._session.execute(
            select(func.count())
            .select_from(PracticeAlias)
            .where(PracticeAlias.tenant_id == tenant_id)
        )
        return result.scalar_one()

    async def list_aliases(self, tenant_id: uuid.UUID) -> list[PracticeAlias]:
        rows = await self._session.execute(
            select(PracticeAlias)
            .where(PracticeAlias.tenant_id == tenant_id)
            .order_by(PracticeAlias.written)
        )
        return list(rows.scalars().all())

    async def keys_by_slug(self, tenant_slug: str) -> dict[str, tuple[str, ...]]:
        """spelling key → abbreviations, what the matcher reads."""
        rows = await self._session.execute(
            select(PracticeAlias.name_key, PracticeAlias.practices)
            .join(Tenant, Tenant.id == PracticeAlias.tenant_id)
            .where(Tenant.slug == tenant_slug)
        )
        return {
            key: abbrevs
            for key, practices in rows.all()
            if (abbrevs := tuple(str(p["abrev"]) for p in practices or () if p.get("abrev")))
        }

    async def remember(
        self,
        tenant_id: uuid.UUID,
        written: str,
        practices: list[tuple[str, str]],
        operator_id: uuid.UUID | None,
    ) -> None:
        """One study → its practices as (abbreviation, Nomen name);
        remembering it again replaces them."""
        values = {
            "id": uuid.uuid4(),
            "tenant_id": tenant_id,
            "written": written[:255],
            "name_key": spelling_key(written)[:255],
            "practices": [{"abrev": a, "nombre": n[:255]} for a, n in practices],
            "operator_id": operator_id,
        }
        stmt = insert(PracticeAlias).values(**values)
        stmt = stmt.on_conflict_do_update(
            constraint="uq_practice_alias_name",
            set_={k: stmt.excluded[k] for k in ("written", "practices", "operator_id")},
        )
        await self._session.execute(stmt)

    async def delete(self, tenant_id: uuid.UUID, alias_id: uuid.UUID) -> bool:
        result = await self._session.execute(
            delete(PracticeAlias).where(
                PracticeAlias.tenant_id == tenant_id, PracticeAlias.id == alias_id
            )
        )
        return result.rowcount > 0
