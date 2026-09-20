"""Request persistence.

The request is the durable paper of a study intake (ADR 0034). One open
request per conversation is enforced by a partial unique index; historical
DONE/HUMAN rows stay. `/reset` deletes every row for the conversation.
"""

from __future__ import annotations

import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.request import RequestForm, RequestStatus, load_request
from app.models import Request


class RequestRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def get_open(self, conversation_id: uuid.UUID) -> Request | None:
        """The in-flight request, if any. DONE/HUMAN/NONE do not count."""
        stmt = (
            select(Request)
            .where(Request.conversation_id == conversation_id)
            .where(
                Request.status.notin_(
                    [
                        RequestStatus.DONE.value,
                        RequestStatus.NONE.value,
                        RequestStatus.HUMAN.value,
                    ]
                )
            )
            .order_by(Request.created_at.desc(), Request.id.desc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def latest_for_conversation(self, conversation_id: uuid.UUID) -> Request | None:
        stmt = (
            select(Request)
            .where(Request.conversation_id == conversation_id)
            .order_by(Request.created_at.desc(), Request.id.desc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def get(self, request_id: uuid.UUID) -> Request | None:
        return await self._session.get(Request, request_id)

    def to_form(self, row: Request | None) -> RequestForm:
        if row is None:
            return RequestForm()
        snapshot = {
            "id": row.id,
            "conversation_id": row.conversation_id,
            "tenant_id": row.tenant_id,
            "kind": row.kind,
            "status": row.status,
            "slots": row.slots or {},
            "needed": list(row.needed or []),
            "confirm": row.confirm,
            "order_id": row.order_id,
        }
        form = load_request(snapshot)
        # load_request treats missing slots as empty RequestSlots; the row
        # stores the slots object itself (not wrapped). Re-parse if needed.
        if (
            isinstance(row.slots, dict)
            and row.slots
            and not any(
                getattr(form.slots, field) is not None
                for field in ("practices", "coverage", "particular", "sede_id", "dni", "has_order")
            )
        ):
            # slots JSON is the RequestSlots dump, not the whole form.
            wrapped = dict(snapshot)
            wrapped["slots"] = row.slots
            form = load_request(wrapped)
        form.id = row.id
        form.conversation_id = row.conversation_id
        form.tenant_id = row.tenant_id
        form.order_id = row.order_id
        return form

    async def upsert(
        self, form: RequestForm, *, conversation_id: uuid.UUID, tenant_id: uuid.UUID
    ) -> Request:
        """Insert or update the open request from a `decide()` snapshot."""
        row = None
        if form.id is not None:
            row = await self.get(form.id)
        if row is None:
            row = await self.get_open(conversation_id)
        slots_dump = form.slots.model_dump(mode="json", exclude_none=True)
        if row is None:
            row = Request(
                id=form.id or uuid.uuid4(),
                conversation_id=conversation_id,
                tenant_id=tenant_id,
                status=form.status.value,
                kind=form.kind.value if form.kind else None,
                slots=slots_dump,
                needed=list(form.needed),
                confirm=form.confirm.value,
                order_id=form.order_id,
            )
            self._session.add(row)
            await self._session.flush()
            form.id = row.id
            return row
        row.status = form.status.value
        row.kind = form.kind.value if form.kind else None
        row.slots = slots_dump
        row.needed = list(form.needed)
        row.confirm = form.confirm.value
        if form.order_id is not None:
            row.order_id = form.order_id
        await self._session.flush()
        form.id = row.id
        return row

    async def delete_for_conversation(self, conversation_id: uuid.UUID) -> int:
        """Drop every request of one conversation (ADR 0016, before orders)."""
        result = await self._session.execute(
            delete(Request)
            .where(Request.conversation_id == conversation_id)
            .execution_options(synchronize_session=False)
        )
        return result.rowcount
