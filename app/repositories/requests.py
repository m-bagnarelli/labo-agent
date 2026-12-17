"""Request persistence: the `requests` row is the stored `IntakeForm`.

One open request per conversation is enforced by a partial unique index;
historical DONE/HUMAN rows stay. `/reset` deletes every row for the
conversation.

`slots` keeps the shape the operator dossier reads — `{field: {value,
source, at}}` — with the insurer under `coverage` (ADR 0034 naming).
"""

from __future__ import annotations

import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.form import Fact, FactSource, FormStatus, IntakeForm
from app.models import Request

# Form field → key in `requests.slots`.
_SLOT_KEYS = {
    "practices": "practices",
    "insurer": "coverage",
    "particular": "particular",
    "sede_id": "sede_id",
    "dni": "dni",
    "has_order": "has_order",
    "home_visit": "home_visit",
    "address": "address",
    "slot": "slot",
}
_UNREAD_KEY = "unread_practice_count"
_AWAITING_PHOTO_KEY = "_awaiting_photo"
_RESUME_NOTE_KEY = "_resume_note"
_ADDRESS_CANDIDATES_KEY = "_address_candidates"
_HOME_VISIT_BY_INSURER_KEY = "_home_visit_by_insurer"
# Stored only when the DNI is waived (a laboratory without LabWin's API, ADR
# 0100), so a reload outside the engine keeps it: absent means required.
_DNI_WAIVED_KEY = "_dni_waived"

CLOSED_STATUSES = (
    FormStatus.DONE.value,
    FormStatus.NONE.value,
    FormStatus.HUMAN.value,
    FormStatus.ABANDONED.value,
)


class RequestRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def get_open(self, conversation_id: uuid.UUID) -> Request | None:
        """The in-flight request, if any. DONE/HUMAN/NONE do not count."""
        stmt = (
            select(Request)
            .where(
                Request.conversation_id == conversation_id, Request.status.notin_(CLOSED_STATUSES)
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

    async def load_open_form(self, conversation_id: uuid.UUID, tenant_id: uuid.UUID) -> IntakeForm:
        """The open request as a form, or a blank one for this conversation."""
        row = await self.get_open(conversation_id)
        if row is None:
            return IntakeForm(conversation_id=conversation_id, tenant_id=tenant_id)
        return to_form(row)

    async def save_form(self, form: IntakeForm) -> Request | None:
        """Insert or update the form's row. A blank form is not stored."""
        if form.status is FormStatus.NONE and form.id is None:
            return None
        row = await self._session.get(Request, form.id) if form.id is not None else None
        if row is None:
            row = Request(
                id=uuid.uuid4(),
                conversation_id=form.conversation_id,
                tenant_id=form.tenant_id,
            )
            self._session.add(row)
        row.status = form.status.value
        row.kind = form.kind.value if form.kind else None
        row.slots = _slots(form)
        row.needed = form.missing()
        row.order_id = form.order_id
        row.attempts = dict(form.attempts)
        row.confirm = "yes" if form.status in (FormStatus.WRITING, FormStatus.DONE) else "pending"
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


def _status(stored: str) -> FormStatus:
    """A request left at the old summary (READY, before ADR 0109) is open
    again: it completes through `complete_request` like any other."""
    status = FormStatus(stored)
    return FormStatus.COLLECTING if status is FormStatus.READY else status


def to_form(row: Request) -> IntakeForm:
    slots = row.slots or {}
    fields: dict[str, Fact | None] = {}
    for field, key in _SLOT_KEYS.items():
        raw = slots.get(key)
        fields[field] = _fact(raw)
    unread = _fact(slots.get(_UNREAD_KEY))
    form = IntakeForm(
        id=row.id,
        conversation_id=row.conversation_id,
        tenant_id=row.tenant_id,
        status=_status(row.status),
        order_id=row.order_id,
        unread_practice_count=int(unread.value) if unread is not None else 0,
        attempts=dict(row.attempts or {}),
        awaiting_photo=slots.get(_AWAITING_PHOTO_KEY),
        resume_note=slots.get(_RESUME_NOTE_KEY),
        address_candidates=list(slots.get(_ADDRESS_CANDIDATES_KEY) or []),
        home_visit_by_insurer=slots.get(_HOME_VISIT_BY_INSURER_KEY),
        **fields,
    )
    form.require_dni(slots.get(_DNI_WAIVED_KEY) is not True)
    return form


def _fact(raw) -> Fact | None:
    if not isinstance(raw, dict) or "value" not in raw:
        return None
    source = raw.get("source")
    if source not in (FactSource.STATED.value, FactSource.FROM_ORDER.value):
        source = FactSource.STATED.value
    return Fact.model_validate({**raw, "source": source})


def _slots(form: IntakeForm) -> dict:
    out: dict = {}
    for field, key in _SLOT_KEYS.items():
        fact = getattr(form, field)
        if fact is not None:
            out[key] = fact.model_dump(mode="json")
    if form.unread_practice_count:
        out[_UNREAD_KEY] = Fact(
            value=form.unread_practice_count, source=FactSource.FROM_ORDER
        ).model_dump(mode="json")
    if form.awaiting_photo:
        out[_AWAITING_PHOTO_KEY] = form.awaiting_photo
    if form.resume_note:
        out[_RESUME_NOTE_KEY] = form.resume_note
    if form.address_candidates:
        out[_ADDRESS_CANDIDATES_KEY] = form.address_candidates
    if form.home_visit_by_insurer:
        out[_HOME_VISIT_BY_INSURER_KEY] = form.home_visit_by_insurer
    if not form.dni_required:
        out[_DNI_WAIVED_KEY] = True
    return out
