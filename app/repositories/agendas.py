"""A laboratory's agendas and their bookings (ADR 0107)."""

import uuid

from sqlalchemy import delete, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Agenda, AgendaBooking, Request

# pg_advisory_xact_lock class for booking writes (coverage 67, catalog 71);
# 107 = ADR 0107.
_LOCK_CLASS = 107


class AgendaRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def lock(self, agenda_id: uuid.UUID) -> None:
        """Serializes bookings of one agenda until the transaction ends, so a
        slot's last place is never given twice."""
        key = int.from_bytes(agenda_id.bytes[:4], "big", signed=True)
        await self._session.execute(select(func.pg_advisory_xact_lock(_LOCK_CLASS, key)))

    async def list(self, tenant_id: uuid.UUID) -> list[Agenda]:
        rows = await self._session.execute(
            select(Agenda).where(Agenda.tenant_id == tenant_id).order_by(Agenda.name)
        )
        return list(rows.scalars().all())

    async def get(self, tenant_id: uuid.UUID, agenda_id: uuid.UUID) -> Agenda | None:
        return await self._session.scalar(
            select(Agenda).where(Agenda.tenant_id == tenant_id, Agenda.id == agenda_id)
        )

    async def count(self, tenant_id: uuid.UUID) -> int:
        result = await self._session.execute(
            select(func.count()).select_from(Agenda).where(Agenda.tenant_id == tenant_id)
        )
        return result.scalar_one()

    async def has_bookings(self, agenda_id: uuid.UUID) -> bool:
        return bool(
            await self._session.scalar(select(exists().where(AgendaBooking.agenda_id == agenda_id)))
        )

    async def delete_for_conversation(self, conversation_id: uuid.UUID) -> int:
        """Drop the bookings of one conversation's requests (ADR 0016, before
        the requests themselves)."""
        result = await self._session.execute(
            delete(AgendaBooking)
            .where(
                or_(
                    AgendaBooking.conversation_id == conversation_id,
                    AgendaBooking.request_id.in_(
                        select(Request.id).where(Request.conversation_id == conversation_id)
                    ),
                )
            )
            .execution_options(synchronize_session=False)
        )
        return result.rowcount
