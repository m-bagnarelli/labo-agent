"""The panel's changes to the mock LabWin's nomenclator (ADR 0069).

The mock's own Nomen (`mock_labwin/data.json`) is never written. A panel row
either adds a practice (`replaces` null) or corrects one mock row, keyed by
`mock_row_key`: its values replace that row in place, or `hidden` removes it.
`effective_nomen` applies them; the bot and the panel both read through it,
so they cannot disagree about what the nomenclator holds. Mock rows nobody
touched keep following `data.json`.
"""

import uuid
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import MockNomenRow, Tenant
from app.providers.knowledge import normalize

MOCK_KEY_PREFIX = "mock:"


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


def mock_row_key(row: dict) -> str:
    """A mock Nomen row's identity. Abrev and name together: the mock has two
    rows with the same name under different abbreviations."""
    return f"{normalize(str(row.get('Abrev') or ''))}|{normalize(str(row.get('Nombre') or ''))}"


@dataclass(frozen=True)
class EffectiveRow:
    # `mock:<mock_row_key>` for an untouched mock row, else the panel row's id.
    key: str
    # mock: as data.json has it · edited: a mock row corrected from the panel
    # · added: a practice the mock does not have
    source: Literal["mock", "edited", "added"]
    row: dict


def effective_nomen(base: list[dict], rows: list[MockNomenRow]) -> list[EffectiveRow]:
    """The mock's Nomen with the panel's changes applied: corrections in the
    mock row's place, hidden rows left out, added practices at the end."""
    corrections = {r.replaces: r for r in rows if r.replaces}
    result: list[EffectiveRow] = []
    for mock_row in base:
        key = mock_row_key(mock_row)
        correction = corrections.get(key)
        if correction is None:
            result.append(EffectiveRow(MOCK_KEY_PREFIX + key, "mock", mock_row))
        elif not correction.hidden:
            result.append(EffectiveRow(str(correction.id), "edited", as_nomen_row(correction)))
    result.extend(EffectiveRow(str(r.id), "added", as_nomen_row(r)) for r in rows if not r.replaces)
    return result


class MockNomenRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def list_rows(self, tenant_id: uuid.UUID) -> list[MockNomenRow]:
        rows = await self._session.execute(
            select(MockNomenRow)
            .where(MockNomenRow.tenant_id == tenant_id)
            .order_by(MockNomenRow.created_at, MockNomenRow.id)
        )
        return list(rows.scalars().all())

    async def list_by_slug(self, tenant_slug: str) -> list[MockNomenRow]:
        rows = await self._session.execute(
            select(MockNomenRow)
            .join(Tenant, Tenant.id == MockNomenRow.tenant_id)
            .where(Tenant.slug == tenant_slug)
            .order_by(MockNomenRow.created_at, MockNomenRow.id)
        )
        return list(rows.scalars().all())

    async def get(self, tenant_id: uuid.UUID, row_id: uuid.UUID) -> MockNomenRow | None:
        row = await self._session.get(MockNomenRow, row_id)
        return row if row is not None and row.tenant_id == tenant_id else None

    async def add(self, row: MockNomenRow) -> MockNomenRow:
        self._session.add(row)
        await self._session.flush()
        return row

    async def delete(self, tenant_id: uuid.UUID, row_id: uuid.UUID) -> bool:
        result = await self._session.execute(
            delete(MockNomenRow).where(
                MockNomenRow.tenant_id == tenant_id, MockNomenRow.id == row_id
            )
        )
        return result.rowcount > 0
