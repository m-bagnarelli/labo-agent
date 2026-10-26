"""A waived DNI survives a reload of the request (2026-10-26).

The preingreso write, a handoff and an operator's practice choice reload the
request with `to_form` and save it again, which recomputes `requests.needed`.
The panel shows every needed field as «Falta», so a laboratory without the API
must not get "dni" back there after its form left the engine.
"""

import uuid

from app.domain.form import FactSource, FormStatus, IntakeForm
from app.models import Conversation, Order
from app.repositories.requests import RequestRepository, to_form


async def _saved_order_without_dni(sessionmaker, tenant, *, dni_required: bool):
    async with sessionmaker() as session, session.begin():
        conversation = Conversation(id=uuid.uuid4(), tenant_id=tenant.id, wa_phone="5491100000000")
        session.add(conversation)
        order = Order(id=uuid.uuid4(), conversation_id=conversation.id)
        session.add(order)
        await session.flush()
        form = IntakeForm(conversation_id=conversation.id, tenant_id=tenant.id)
        form.require_dni(dni_required)
        form.status = FormStatus.COLLECTING
        form.record("has_order", True, FactSource.FROM_ORDER)
        form.record("particular", True)
        form.record("sede_id", "centro")
        form.order_id = order.id
        row = await RequestRepository(session).save_form(form)
        return conversation.id, row.id


async def _reload_and_save(sessionmaker, conversation_id):
    """What `process_write`, `derive_to_human` and `resolve_practices` do."""
    async with sessionmaker() as session, session.begin():
        requests = RequestRepository(session)
        row = await requests.latest_for_conversation(conversation_id)
        form = to_form(row)
        form.status = FormStatus.HUMAN
        saved = await requests.save_form(form)
        return form, list(saved.needed or [])


async def test_a_waived_dni_stays_waived_after_a_reload(sessionmaker, tenant):
    conversation_id, _ = await _saved_order_without_dni(sessionmaker, tenant, dni_required=False)

    form, needed = await _reload_and_save(sessionmaker, conversation_id)

    assert "dni" not in form.missing()
    assert "dni" not in needed


async def test_a_required_dni_is_still_required_after_a_reload(sessionmaker, tenant):
    conversation_id, _ = await _saved_order_without_dni(sessionmaker, tenant, dni_required=True)

    form, needed = await _reload_and_save(sessionmaker, conversation_id)

    assert "dni" in form.missing()
    assert "dni" in needed
