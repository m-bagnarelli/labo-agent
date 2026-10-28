"""A laboratory's agendas and their bookings (ADR 0107)."""

import uuid
from datetime import datetime

from sqlalchemy import delete, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Agenda, AgendaBooking, Conversation, Request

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

    async def for_tenant(self, tenant_id: uuid.UUID) -> list[Agenda]:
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

    async def booked_counts(
        self, agenda_id: uuid.UUID, since: datetime, until: datetime
    ) -> dict[datetime, int]:
        """Booked places per slot start in [since, until]."""
        rows = await self._session.execute(
            select(AgendaBooking.starts_at, func.count())
            .where(
                AgendaBooking.agenda_id == agenda_id,
                AgendaBooking.status == "booked",
                AgendaBooking.starts_at >= since,
                AgendaBooking.starts_at <= until,
            )
            .group_by(AgendaBooking.starts_at)
        )
        return dict(rows.all())

    async def booking_for_request(self, request_id: uuid.UUID) -> AgendaBooking | None:
        return await self._session.scalar(
            select(AgendaBooking).where(
                AgendaBooking.request_id == request_id, AgendaBooking.status == "booked"
            )
        )

    async def bookings_between(
        self, tenant_id: uuid.UUID, since: datetime, until: datetime
    ) -> list[tuple[AgendaBooking, str, str | None]]:
        """Booked rows starting in [since, until), soonest first, with their
        agenda's name and the patient's phone."""
        rows = await self._session.execute(
            select(AgendaBooking, Agenda.name, Conversation.wa_phone)
            .join(Agenda, Agenda.id == AgendaBooking.agenda_id)
            .outerjoin(Conversation, Conversation.id == AgendaBooking.conversation_id)
            .where(
                AgendaBooking.tenant_id == tenant_id,
                AgendaBooking.status == "booked",
                AgendaBooking.starts_at >= since,
                AgendaBooking.starts_at < until,
            )
            .order_by(AgendaBooking.starts_at, AgendaBooking.created_at)
        )
        return [tuple(row) for row in rows.all()]

    async def get_booking(
        self, tenant_id: uuid.UUID, booking_id: uuid.UUID
    ) -> AgendaBooking | None:
        return await self._session.scalar(
            select(AgendaBooking).where(
                AgendaBooking.tenant_id == tenant_id, AgendaBooking.id == booking_id
            )
        )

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

    async def rename_exempt(self, tenant_id: uuid.UUID, renamed: dict[str, str]) -> None:
        """Follow coverage renames (`{new_key: old_key}`) in every home-visit
        agenda's exempt insurers, inside the rename's transaction."""
        old_to_new = {old: new for new, old in renamed.items()}
        for agenda in await self.for_tenant(tenant_id):
            settings = dict(agenda.home_visit or {})
            keys = settings.get("exempt_insurers") or []
            scheduled = settings.get("insurer_scheduled") or []
            if not any(k in old_to_new for k in [*keys, *(r.get("key") for r in scheduled)]):
                continue
            settings["exempt_insurers"] = list(
                dict.fromkeys(old_to_new.get(key, key) for key in keys)
            )
            settings["insurer_scheduled"] = [
                {**row, "key": old_to_new.get(row.get("key"), row.get("key"))} for row in scheduled
            ]
            agenda.home_visit = settings

    async def active_home_visit(self, tenant_id: uuid.UUID) -> Agenda | None:
        """The laboratory's active home-visit agenda (at most one)."""
        return await self._session.scalar(
            select(Agenda).where(
                Agenda.tenant_id == tenant_id,
                Agenda.kind == "home_visit",
                Agenda.active.is_(True),
            )
        )
