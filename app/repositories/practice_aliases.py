"""Practice names an operator resolved once, «usar siempre esta» (ADR 0072)."""

import uuid

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PracticeAlias, Tenant
from app.services.gates import spelling_key


class PracticeAliasRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def list_aliases(self, tenant_id: uuid.UUID) -> list[PracticeAlias]:
        rows = await self._session.execute(
            select(PracticeAlias)
            .where(PracticeAlias.tenant_id == tenant_id)
            .order_by(PracticeAlias.written)
        )
        return list(rows.scalars().all())

    async def keys_by_slug(self, tenant_slug: str) -> dict[str, str]:
        """spelling key → abbreviation, what the matcher reads."""
        rows = await self._session.execute(
            select(PracticeAlias.name_key, PracticeAlias.abrev)
            .join(Tenant, Tenant.id == PracticeAlias.tenant_id)
            .where(Tenant.slug == tenant_slug)
        )
        return {key: abrev for key, abrev in rows.all()}

    async def remember(
        self,
        tenant_id: uuid.UUID,
        written: str,
        abrev: str,
        nombre: str,
        operator_id: uuid.UUID | None,
    ) -> None:
        """One name → one practice; remembering it again replaces the choice."""
        values = {
            "id": uuid.uuid4(),
            "tenant_id": tenant_id,
            "written": written[:255],
            "name_key": spelling_key(written)[:255],
            "abrev": abrev,
            "nombre": nombre[:255],
            "operator_id": operator_id,
        }
        stmt = insert(PracticeAlias).values(**values)
        stmt = stmt.on_conflict_do_update(
            constraint="uq_practice_alias_name",
            set_={k: stmt.excluded[k] for k in ("written", "abrev", "nombre", "operator_id")},
        )
        await self._session.execute(stmt)

    async def delete(self, tenant_id: uuid.UUID, alias_id: uuid.UUID) -> bool:
        result = await self._session.execute(
            delete(PracticeAlias).where(
                PracticeAlias.tenant_id == tenant_id, PracticeAlias.id == alias_id
            )
        )
        return result.rowcount > 0
