"""Practices added to the mock LabWin's nomenclator from the panel (ADR 0069).

Rows are kept in LabWin's own `Nomen` shape by `as_nomen_row` so the merge in
`LabwinTables` hands the gates and tools exactly what the mock would.
"""

import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import MockNomenRow, Operator, Tenant


def as_nomen_row(row: MockNomenRow) -> dict[str, str]:
    """LabWin answers every value as a string, Unidades/Metodo included."""
    return {
        "Abrev": row.abrev,
        "Nombre": row.nombre,
        "Codigo": row.codigo,
        "Precio": row.precio,
        "Unidades": "",
        "Metodo": "",
    }


class MockNomenRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def list_rows(self, tenant_id: uuid.UUID) -> list[tuple[MockNomenRow, str | None]]:
        """Oldest first, with the username of whoever added each one."""
        rows = await self._session.execute(
            select(MockNomenRow, Operator.username)
            .outerjoin(Operator, Operator.id == MockNomenRow.operator_id)
            .where(MockNomenRow.tenant_id == tenant_id)
            .order_by(MockNomenRow.created_at, MockNomenRow.id)
        )
        return [(row, username) for row, username in rows.all()]

    async def list_by_slug(self, tenant_slug: str) -> list[MockNomenRow]:
        rows = await self._session.execute(
            select(MockNomenRow)
            .join(Tenant, Tenant.id == MockNomenRow.tenant_id)
            .where(Tenant.slug == tenant_slug)
            .order_by(MockNomenRow.created_at, MockNomenRow.id)
        )
        return list(rows.scalars().all())

    async def add(self, row: MockNomenRow) -> MockNomenRow:
        self._session.add(row)
        await self._session.flush()
        # created_at comes from the database; load it before the session ends.
        await self._session.refresh(row)
        return row

    async def delete(self, tenant_id: uuid.UUID, row_id: uuid.UUID) -> bool:
        result = await self._session.execute(
            delete(MockNomenRow).where(
                MockNomenRow.tenant_id == tenant_id, MockNomenRow.id == row_id
            )
        )
        return result.rowcount > 0
