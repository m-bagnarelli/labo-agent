"""The practice catalog in Postgres (ADR 0071)."""

import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import PracticeRecord, Tenant
from app.providers.knowledge import normalize
from app.services.practice_catalog import PracticeEntry

# pg_advisory_xact_lock class for catalog writes (coverage uses its own).
_LOCK_CLASS = 71


def to_entry(record: PracticeRecord) -> PracticeEntry:
    return PracticeEntry(
        abrev=record.abrev,
        nombre=record.nombre,
        realization_days=list(record.realization_days or []),
        turnaround_days=record.turnaround_days,
        not_done=record.not_done,
    )


def fill(record: PracticeRecord, entry: PracticeEntry) -> None:
    record.abrev = entry.abrev
    record.nombre = entry.nombre
    record.name_key = normalize(entry.nombre)
    record.realization_days = list(entry.realization_days)
    record.turnaround_days = entry.turnaround_days
    record.not_done = entry.not_done


class PracticeRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def lock(self, tenant_id: uuid.UUID) -> None:
        """Serializes a tenant's catalog writes until the transaction ends."""
        key = int.from_bytes(tenant_id.bytes[:4], "big", signed=True)
        await self._session.execute(select(func.pg_advisory_xact_lock(_LOCK_CLASS, key)))

    async def count(self, tenant_id: uuid.UUID) -> int:
        result = await self._session.execute(
            select(func.count())
            .select_from(PracticeRecord)
            .where(PracticeRecord.tenant_id == tenant_id)
        )
        return result.scalar_one()

    async def list_records(self, tenant_id: uuid.UUID) -> list[PracticeRecord]:
        rows = await self._session.execute(
            select(PracticeRecord)
            .where(PracticeRecord.tenant_id == tenant_id)
            .order_by(PracticeRecord.position, PracticeRecord.abrev)
        )
        return list(rows.scalars().all())

    async def list_by_slug(self, tenant_slug: str) -> list[PracticeEntry]:
        rows = await self._session.execute(
            select(PracticeRecord)
            .join(Tenant, Tenant.id == PracticeRecord.tenant_id)
            .where(Tenant.slug == tenant_slug)
            .order_by(PracticeRecord.position, PracticeRecord.abrev)
        )
        return [to_entry(r) for r in rows.scalars().all()]

    async def not_done_by_slug(self, tenant_slug: str) -> frozenset[str]:
        """The abbreviations the laboratory does not do (ADR 0103)."""
        rows = await self._session.execute(
            select(PracticeRecord.abrev)
            .join(Tenant, Tenant.id == PracticeRecord.tenant_id)
            .where(Tenant.slug == tenant_slug, PracticeRecord.not_done.is_(True))
        )
        return frozenset(rows.scalars().all())

    async def get(self, tenant_id: uuid.UUID, abrev: str) -> PracticeRecord | None:
        row = await self._session.execute(
            select(PracticeRecord).where(
                PracticeRecord.tenant_id == tenant_id, PracticeRecord.abrev == abrev
            )
        )
        return row.scalar_one_or_none()

    async def next_position(self, tenant_id: uuid.UUID) -> int:
        records = await self.list_records(tenant_id)
        return max((r.position for r in records), default=-1) + 1

    async def add(self, record: PracticeRecord) -> PracticeRecord:
        self._session.add(record)
        await self._session.flush()
        return record

    async def delete(self, tenant_id: uuid.UUID, abrev: str) -> bool:
        result = await self._session.execute(
            delete(PracticeRecord).where(
                PracticeRecord.tenant_id == tenant_id, PracticeRecord.abrev == abrev
            )
        )
        return result.rowcount > 0

    async def replace_all(self, tenant_id: uuid.UUID, entries: list[PracticeEntry]) -> None:
        """The catalog becomes `entries`, in their order. A practice marked
        «no se hace» in the panel stays marked: LabWin's export does not say
        it (ADR 0103)."""
        kept = set(
            (
                await self._session.execute(
                    select(PracticeRecord.abrev).where(
                        PracticeRecord.tenant_id == tenant_id, PracticeRecord.not_done.is_(True)
                    )
                )
            ).scalars()
        )
        await self._session.execute(
            delete(PracticeRecord).where(PracticeRecord.tenant_id == tenant_id)
        )
        for position, entry in enumerate(entries):
            record = PracticeRecord(tenant_id=tenant_id, position=position)
            fill(record, entry)
            record.not_done = entry.not_done or entry.abrev in kept
            self._session.add(record)
        await self._session.flush()
