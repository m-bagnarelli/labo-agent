"""Conversation persistence. State transition *rules* live in
app.domain.conversation; services enforce them — this repository only persists.
"""

import uuid
from datetime import UTC, datetime
from typing import NamedTuple

from sqlalchemy import and_, case, func, or_, select, true
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.conversation import (
    CASE_IDLE,
    HELD_STATES,
    QUEUE_GROUP_STATES,
    ConversationState,
    QueueGroup,
)
from app.models import (
    CaseResolution,
    Conversation,
    LabwinWrite,
    Message,
    Operator,
    Order,
    Request,
    Sede,
    TurnDebug,
    WhatsAppNumber,
)
from app.repositories.messages import UNDELIVERED_TYPE
from app.repositories.requests import RequestRepository
from app.repositories.resolutions import ResolutionRepository, ResolutionView
from app.repositories.turn_debug import TurnDebugRepository


class QueueRow(NamedTuple):
    """One row of the operator queue, joined at read time."""

    conversation: Conversation
    last_message: str | None
    last_message_at: datetime | None
    sede_name: str | None
    extraction: dict | None
    labwin_failed: bool
    # Display name of the operator holding a taken conversation (ADR 0085).
    holder_name: str | None = None
    # Direction of the latest message: "in" means the patient is waiting.
    last_direction: str | None = None
    # When the case ended (alta or «Finalizar»), while the patient has not written since.
    closed_at: datetime | None = None
    # When the patient last wrote: past `CASE_IDLE`, WhatsApp takes only templates (ADR 0090).
    last_inbound_at: datetime | None = None


class Dossier(NamedTuple):
    """One conversation's full detail for the dossier panel."""

    conversation: Conversation
    sede_name: str | None
    order: Order | None
    labwin_error: str | None
    # Last LabWin write for this order, when one exists. The panel uses
    # `status` to tell a real write (`success`) from a prepared one
    # (`preingreso`/`paused`) and a failure; `labwin_base_url` is how it knows the
    # write hit mock_labwin rather than the laboratory (ADR 0023).
    labwin_write_status: str | None
    labwin_base_url: str | None
    request: Request | None
    llm_turns: list[TurnDebug]
    # The latest operator close (ADR 0065), if the case was ever finalized.
    resolution: ResolutionView | None = None
    # Display name of the operator holding a taken conversation (ADR 0085).
    holder_name: str | None = None


def _write_error(write: LabwinWrite) -> str:
    """Human-readable reason a LabWin write failed, for the operator panel.

    The response shape is LabWin's, not ours, so prefer its message fields and
    fall back to the status code rather than dumping raw JSON at the operator.
    """
    response = write.response if isinstance(write.response, dict) else {}
    for key in ("mensaje", "message", "detail", "error"):
        value = response.get(key)
        if isinstance(value, str) and value.strip():
            return value
    if write.status_code:
        return f"LabWin respondió {write.status_code} al escribir la orden."
    return "La escritura en LabWin falló sin detalle."


class ConversationRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def get_or_create(
        self, tenant_id: uuid.UUID, whatsapp_number_id: uuid.UUID, wa_phone: str
    ) -> Conversation:
        """Concurrency-safe upsert on (tenant, number, patient) (ADR 0089)."""
        stmt = (
            insert(Conversation)
            .values(
                id=uuid.uuid4(),
                tenant_id=tenant_id,
                whatsapp_number_id=whatsapp_number_id,
                wa_phone=wa_phone,
                context={},
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "whatsapp_number_id", "wa_phone"])
        )
        await self._session.execute(stmt)
        result = await self._session.execute(
            select(Conversation).where(
                Conversation.tenant_id == tenant_id,
                Conversation.whatsapp_number_id == whatsapp_number_id,
                Conversation.wa_phone == wa_phone,
            )
        )
        return result.scalar_one()

    async def sender_number(self, conversation_id: uuid.UUID) -> str | None:
        """The ``phone_number_id`` a conversation's replies leave from: the
        number the patient wrote to (ADR 0089). None for a conversation with
        no number (tests, rows from before numbers)."""
        result = await self._session.execute(
            select(WhatsAppNumber.phone_number_id)
            .join(Conversation, Conversation.whatsapp_number_id == WhatsAppNumber.id)
            .where(Conversation.id == conversation_id)
        )
        return result.scalar_one_or_none()

    async def list_with_last_message(
        self,
        group: QueueGroup | None,
        limit: int,
        offset: int,
        tenant_id: uuid.UUID | None = None,
    ) -> list[QueueRow]:
        """Admin panel's main table: conversations newest-activity-first, each
        paired with everything the operator queue renders — most recent
        message, sede, the latest order's extraction (for the patient name)
        and whether that order's last LabWin write failed.

        All of it in one query via LATERAL joins: the panel lists hundreds of
        conversations, so an N+1 here would be felt. `group` filters by the
        queue's group (`QUEUE_GROUP_STATES`; CLOSED by `closed_at`; OPEN is
        everything else).
        `tenant_id` scopes the queue to one laboratory (SPA cookie); omit it
        for the bearer superuser.
        """
        last_message = (
            select(Message.content, Message.created_at, Message.direction)
            # A text that never reached the patient (ADR 0093) is no answer:
            # the patient still has the last word.
            .where(Message.conversation_id == Conversation.id, Message.type != UNDELIVERED_TYPE)
            .order_by(Message.created_at.desc())
            .limit(1)
            .lateral("last_message")
        )
        last_order = (
            select(Order.id.label("id"), Order.extraction.label("extraction"))
            .where(Order.conversation_id == Conversation.id)
            .order_by(Order.created_at.desc())
            .limit(1)
            .lateral("last_order")
        )
        # Correlates to the lateral above — laterals resolve left to right.
        last_write = (
            select(LabwinWrite.status.label("status"))
            .where(LabwinWrite.order_id == last_order.c.id)
            .order_by(LabwinWrite.created_at.desc())
            .limit(1)
            .lateral("last_write")
        )
        last_inbound = (
            select(Message.created_at.label("at"))
            .where(Message.conversation_id == Conversation.id, Message.direction == "in")
            .order_by(Message.created_at.desc())
            .limit(1)
            .lateral("last_inbound")
        )
        last_resolution = (
            select(CaseResolution.created_at.label("at"))
            .where(CaseResolution.conversation_id == Conversation.id)
            .order_by(CaseResolution.created_at.desc())
            .limit(1)
            .lateral("last_resolution")
        )
        closed_at = _closed_at(last_inbound.c.at, last_resolution.c.at)
        stmt = (
            select(
                Conversation,
                last_message.c.content,
                last_message.c.created_at,
                Sede.name,
                last_order.c.extraction,
                last_write.c.status,
                Operator.display_name,
                last_message.c.direction,
                closed_at,
                last_inbound.c.at,
            )
            .outerjoin(Sede, Sede.id == Conversation.sede_id)
            .outerjoin(Operator, Operator.id == Conversation.controlled_by_operator_id)
            .outerjoin(last_message, true())
            .outerjoin(last_order, true())
            .outerjoin(last_write, true())
            .outerjoin(last_inbound, true())
            .outerjoin(last_resolution, true())
            .order_by(Conversation.updated_at.desc())
            .limit(limit)
            .offset(offset)
        )
        if group is QueueGroup.OPEN:
            stmt = stmt.where(
                Conversation.state.not_in([s.value for s in HELD_STATES]), closed_at.is_(None)
            )
        elif group is QueueGroup.CLOSED:
            stmt = stmt.where(closed_at.is_not(None))
        elif group is not None:
            stmt = stmt.where(Conversation.state.in_([s.value for s in QUEUE_GROUP_STATES[group]]))
        if tenant_id is not None:
            stmt = stmt.where(Conversation.tenant_id == tenant_id)
        result = await self._session.execute(stmt)
        return [
            QueueRow(
                conversation=row[0],
                last_message=row[1],
                last_message_at=row[2],
                sede_name=row[3],
                extraction=row[4],
                labwin_failed=row[5] == "failed",
                holder_name=row[6],
                last_direction=row[7],
                closed_at=row[8],
                last_inbound_at=row[9],
            )
            for row in result.all()
        ]

    async def get_dossier(
        self, conversation_id: uuid.UUID, tenant_id: uuid.UUID | None = None
    ) -> Dossier | None:
        """Everything the dossier panel renders for one conversation: sede, the
        latest order, the open (or latest) request form, and, when that order's
        last LabWin write failed, the error it returned. None when the
        conversation does not exist."""
        stmt = (
            select(Conversation, Sede.name, Operator.display_name)
            .outerjoin(Sede, Sede.id == Conversation.sede_id)
            .outerjoin(Operator, Operator.id == Conversation.controlled_by_operator_id)
            .where(Conversation.id == conversation_id)
        )
        if tenant_id is not None:
            stmt = stmt.where(Conversation.tenant_id == tenant_id)
        row = (await self._session.execute(stmt)).first()
        if row is None:
            return None
        conversation, sede_name, holder_name = row

        order = (
            await self._session.execute(
                select(Order)
                .where(Order.conversation_id == conversation_id)
                .order_by(Order.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()

        request = await RequestRepository(self._session).get_open(conversation_id)
        if request is None:
            request = (
                await self._session.execute(
                    select(Request)
                    .where(Request.conversation_id == conversation_id)
                    .order_by(Request.created_at.desc(), Request.id.desc())
                    .limit(1)
                )
            ).scalar_one_or_none()

        labwin_error = None
        labwin_write_status = None
        labwin_base_url = None
        if order is not None:
            last_write = (
                await self._session.execute(
                    select(LabwinWrite, Sede.labwin_base_url)
                    .outerjoin(Sede, Sede.id == LabwinWrite.sede_id)
                    .where(LabwinWrite.order_id == order.id)
                    .order_by(LabwinWrite.created_at.desc())
                    .limit(1)
                )
            ).first()
            if last_write is not None:
                write, write_url = last_write
                labwin_write_status = write.status
                labwin_base_url = write_url
                if write.status == "failed":
                    labwin_error = _write_error(write)

        return Dossier(
            conversation=conversation,
            sede_name=sede_name,
            order=order,
            labwin_error=labwin_error,
            labwin_write_status=labwin_write_status,
            labwin_base_url=labwin_base_url,
            request=request,
            llm_turns=await TurnDebugRepository(self._session).list_for_conversation(
                conversation_id
            ),
            resolution=await ResolutionRepository(self._session).latest_for_conversation(
                conversation_id
            ),
            holder_name=holder_name,
        )

    async def set_state(self, conversation: Conversation, state: str) -> None:
        """The single chokepoint for FSM moves — hence the only place
        state_changed_at is stamped. A no-op transition leaves it alone so
        re-entering the same state does not reset the operator's wait clock.
        Leaving CONTROLADO_POR_HUMANO releases its holder (ADR 0085), whatever
        moved it: give back, finalize, derive, practice pick or /reset."""
        if conversation.state != state:
            conversation.state = state
            conversation.state_changed_at = datetime.now(UTC)
        if state != ConversationState.CONTROLADO_POR_HUMANO.value:
            conversation.controlled_by_operator_id = None
        await self._session.flush()

    async def acquire_lock(self, conversation_id: uuid.UUID) -> None:
        """Transaction-scoped advisory lock serializing work per conversation.
        Released automatically at commit/rollback."""
        from sqlalchemy import func
        from sqlalchemy import select as sa_select

        # Advisory locks take bigints; derive a stable 64-bit key from the UUID.
        key = int.from_bytes(conversation_id.bytes[:8], "big", signed=True)
        await self._session.execute(sa_select(func.pg_advisory_xact_lock(key)))


def _closed_at(last_inbound, last_resolution):
    """When the conversation's case ended, while the patient has not written
    since; NULL otherwise. An alta leaves it DONE (since `state_changed_at`);
    «Finalizar», or a request abandoned for a day, leaves it INICIO with a
    resolution (ADR 0065/0090). General chat also ends `CASE_IDLE` after the
    patient's last message (ADR 0090): a question answered a day ago is over."""
    general_chat = Conversation.state.in_(
        [ConversationState.DONE.value, ConversationState.INICIO.value]
    )
    ended = case(
        (
            Conversation.state == ConversationState.DONE.value,
            func.coalesce(Conversation.state_changed_at, Conversation.updated_at),
        ),
        (Conversation.state == ConversationState.INICIO.value, last_resolution),
        else_=None,
    )
    # Strictly before: a patient back after a day writes in the same
    # transaction that closes the abandoned request (ADR 0090).
    closed = case(
        (and_(ended.is_not(None), or_(last_inbound.is_(None), last_inbound < ended)), ended),
        else_=None,
    )
    idle = case(
        (and_(general_chat, last_inbound < func.now() - CASE_IDLE), last_inbound + CASE_IDLE),
        else_=None,
    )
    return func.coalesce(closed, idle).label("closed_at")
