"""Per-turn agent record for the operator dossier.

The tools engine stores its masked tool transcript here (ADR 0061); rows from
before it keep the Haiku/Jev shape (ADR 0039). Messages stay append-only, so
this table is the updatable record (a photo's outcome turn is appended to its
row). `/reset` deletes the rows before messages (FK).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import TurnDebug

_LIST_LIMIT = 30


class TurnDebugRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def insert(
        self,
        *,
        conversation_id: uuid.UUID,
        inbound_message_id: uuid.UUID,
        patient_text: str | None,
        haiku: dict,
        jev: dict,
    ) -> None:
        row = TurnDebug(
            conversation_id=conversation_id,
            inbound_message_id=inbound_message_id,
            patient_text=patient_text,
            haiku=haiku,
            jev=jev,
        )
        self._session.add(row)
        await self._session.flush()

    async def record_turn(
        self,
        *,
        conversation_id: uuid.UUID,
        inbound_message_id: uuid.UUID,
        patient_text: str | None,
        payload: dict,
    ) -> None:
        """One desk turn. A later turn anchored on the same message (the photo
        outcome after its ack) is appended under `followups`."""
        row = await self._by_inbound(inbound_message_id)
        if row is None:
            await self.insert(
                conversation_id=conversation_id,
                inbound_message_id=inbound_message_id,
                patient_text=patient_text,
                haiku=payload,
                jev={},
            )
            return
        haiku = dict(row.haiku or {})
        haiku["followups"] = [*haiku.get("followups", []), payload]
        row.haiku = haiku
        row.updated_at = datetime.now(UTC)
        await self._session.flush()

    async def patch_haiku_render(self, inbound_message_id: uuid.UUID, render: dict) -> None:
        row = await self._by_inbound(inbound_message_id)
        if row is None:
            return
        haiku = dict(row.haiku or {})
        haiku["render"] = render
        row.haiku = haiku
        row.updated_at = datetime.now(UTC)
        await self._session.flush()

    async def patch_jev(self, inbound_message_id: uuid.UUID, jev: dict) -> None:
        await self._session.execute(
            update(TurnDebug)
            .where(TurnDebug.inbound_message_id == inbound_message_id)
            .values(jev=jev, updated_at=datetime.now(UTC))
            .execution_options(synchronize_session=False)
        )

    async def list_for_conversation(self, conversation_id: uuid.UUID) -> list[TurnDebug]:
        """Newest first — the operator is looking at the turn just sent."""
        stmt = (
            select(TurnDebug)
            .where(TurnDebug.conversation_id == conversation_id)
            .order_by(TurnDebug.created_at.desc(), TurnDebug.id.desc())
            .limit(_LIST_LIMIT)
        )
        return list((await self._session.execute(stmt)).scalars())

    async def delete_for_conversation(self, conversation_id: uuid.UUID) -> int:
        result = await self._session.execute(
            delete(TurnDebug)
            .where(TurnDebug.conversation_id == conversation_id)
            .execution_options(synchronize_session=False)
        )
        return result.rowcount

    async def _by_inbound(self, inbound_message_id: uuid.UUID) -> TurnDebug | None:
        stmt = select(TurnDebug).where(TurnDebug.inbound_message_id == inbound_message_id)
        return (await self._session.execute(stmt)).scalar_one_or_none()
