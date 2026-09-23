"""Case resolutions: an operator closed a handed-off case (ADR 0065).

Insert-only outside `/reset`, which deletes a conversation's rows before its
requests and orders (FK).
"""

import uuid
from typing import NamedTuple

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import CaseResolution, Operator


class ResolutionView(NamedTuple):
    """The latest close, with the operator's username for the dossier."""

    resolution: CaseResolution
    operator_username: str | None


class ResolutionRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def add(self, resolution: CaseResolution) -> None:
        self._session.add(resolution)
        await self._session.flush()

    async def exists_for_request(self, request_id: uuid.UUID) -> bool:
        stmt = select(CaseResolution.id).where(CaseResolution.request_id == request_id).limit(1)
        return (await self._session.execute(stmt)).first() is not None

    async def latest_for_conversation(self, conversation_id: uuid.UUID) -> ResolutionView | None:
        stmt = (
            select(CaseResolution, Operator.username)
            .outerjoin(Operator, Operator.id == CaseResolution.operator_id)
            .where(CaseResolution.conversation_id == conversation_id)
            .order_by(CaseResolution.created_at.desc(), CaseResolution.id.desc())
            .limit(1)
        )
        row = (await self._session.execute(stmt)).first()
        return ResolutionView(row[0], row[1]) if row is not None else None

    async def delete_for_conversation(self, conversation_id: uuid.UUID) -> int:
        result = await self._session.execute(
            delete(CaseResolution)
            .where(CaseResolution.conversation_id == conversation_id)
            .execution_options(synchronize_session=False)
        )
        return result.rowcount
