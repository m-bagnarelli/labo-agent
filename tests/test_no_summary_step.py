"""No summary to confirm (ADR 0109): every laboratory closes an order with the
preingreso, so `confirm_order` is gone and nothing sets READY. A request a
patient left at the old summary (`READY`, with its confirmation hash) still
loads, as an open request that completes again through `complete_request`."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import select
from test_order_gates import FakeTables, _as_read

from app.domain.conversation import ConversationState, can_transition, state_for_form
from app.domain.form import FactSource, FormStatus, IntakeForm
from app.domain.order import ExtractedPractice, OrderExtraction
from app.domain.tenant import Sede
from app.domain.tenant import Tenant as TenantConfig
from app.models import Conversation, Request
from app.repositories.requests import RequestRepository
from app.services.desk.tools import TERMINAL_TOOLS, DeskTools, DeskTurn, tool_definitions


def test_the_model_is_not_offered_confirm_order():
    for home_visits in (False, True):
        names = {tool["name"] for tool in tool_definitions(home_visits=home_visits)}
        assert "confirm_order" not in names
        assert "complete_request" in names
    assert "confirm_order" not in TERMINAL_TOOLS


def test_the_model_state_has_no_pending_confirmation():
    assert "awaiting_confirmation" not in IntakeForm().state_for_model()


async def _stored_ready_request(sessionmaker, tenant) -> uuid.UUID:
    """A request saved at the old summary, as staging may still hold one."""
    form = IntakeForm(tenant_id=tenant.id)
    form.status = FormStatus.COLLECTING
    form.record("practices", [p.model_dump() for p in _as_read()], FactSource.FROM_ORDER)
    form.record("has_order", True, FactSource.FROM_ORDER)
    form.record("sede_id", "centro")
    form.record("particular", True)
    form.record("dni", "30111222")
    async with sessionmaker() as session, session.begin():
        conversation = Conversation(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            wa_phone="5491100000000",
            state=ConversationState.READY.value,
        )
        session.add(conversation)
        await session.flush()
        form.conversation_id = conversation.id
        await RequestRepository(session).save_form(form)
        row = (await session.execute(select(Request))).scalars().one()
        row.status = "READY"
        row.confirmation_hash = "f" * 64
        row.summary_sent_at = datetime.now(UTC)
    return conversation.id


async def test_a_stored_ready_request_loads_open_and_completes(sessionmaker, tenant):
    conversation_id = await _stored_ready_request(sessionmaker, tenant)

    async with sessionmaker() as session:
        form = await RequestRepository(session).load_open_form(conversation_id, tenant.id)

    assert form.id is not None
    assert form.status is FormStatus.COLLECTING
    target = state_for_form(form, ConversationState.READY)
    assert target is ConversationState.COLLECTING
    assert can_transition(ConversationState.READY, target)

    # The order row itself is not needed here: `complete_request` reads the extraction.
    form.order_id = uuid.uuid4()
    assert form.missing() == []
    turn = DeskTurn(
        tenant=TenantConfig(id="labdemo", name="LAB DEMO", sedes=[Sede(id="centro", name="C")]),
        form=form,
        knowledge=None,
        tables=FakeTables(),
        extraction=OrderExtraction(
            is_medical_order=True,
            practices=[
                ExtractedPractice(name=p.as_written, abbreviation=p.abbreviation)
                for p in _as_read()
            ],
        ),
        patient_text="",
        now=datetime.now(UTC),
    )

    result, is_error = await DeskTools(turn).run("complete_request", {})

    assert (result, is_error) == ({"ok": True, "preingreso": True}, False)
    assert turn.terminal.kind == "writing"
    assert form.status is FormStatus.WRITING
    assert turn.enqueue_write
    assert can_transition(ConversationState.READY, state_for_form(form, ConversationState.READY))
