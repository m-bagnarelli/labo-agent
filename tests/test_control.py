"""A taken conversation is one operator's (ADR 0085): take, take away, write,
give back, finalize, pick practices; who wrote each message; «Sin responder»."""

import uuid

import pytest
from conftest import ADMIN_TOKEN, login, make_operator
from sqlalchemy import select

from app.config import Settings
from app.domain.conversation import ConversationState
from app.models import Conversation, Message, OutboxItem
from app.workers.outbox import OutboxWorker

TAKEN = ConversationState.CONTROLADO_POR_HUMANO.value
DERIVED = ConversationState.DERIVADO_HUMANO.value


@pytest.fixture
async def conversation(sessionmaker, tenant) -> Conversation:
    async with sessionmaker() as session, session.begin():
        row = Conversation(
            id=uuid.uuid4(), tenant_id=tenant.id, wa_phone="5490000000001", state=DERIVED
        )
        session.add(row)
    return row


@pytest.fixture
async def people(client_factory, sessionmaker, tenant):
    """Ana and Bruno, logged in, each with their own browser."""
    ana = await make_operator(sessionmaker, tenant, "ana.op")
    bruno = await make_operator(sessionmaker, tenant, "bruno.op")
    ana_client, bruno_client = client_factory(), client_factory()
    await login(ana_client, "ana.op")
    await login(bruno_client, "bruno.op")
    return {"ana": (ana, ana_client), "bruno": (bruno, bruno_client)}


async def _state(sessionmaker, conversation_id):
    async with sessionmaker() as session:
        row = await session.get(Conversation, conversation_id)
    return row.state, row.controlled_by_operator_id


def _url(conversation, action: str) -> str:
    return f"/admin/conversations/{conversation.id}/{action}"


async def test_take_records_the_holder(people, sessionmaker, conversation):
    ana, ana_client = people["ana"]
    _, bruno_client = people["bruno"]
    assert (await ana_client.post(_url(conversation, "take-control"), json={})).status_code == 200
    assert await _state(sessionmaker, conversation.id) == (TAKEN, ana.id)
    seen = (await bruno_client.get(f"/admin/conversations/{conversation.id}")).json()
    assert seen["controlled_by"] == {"id": str(ana.id), "display_name": "Ana"}
    listed = (await bruno_client.get("/admin/conversations")).json()
    assert listed[0]["controlled_by"]["display_name"] == "Ana"


async def test_writing_needs_holding_it(people, conversation):
    _, ana_client = people["ana"]
    _, bruno_client = people["bruno"]
    before = await ana_client.post(_url(conversation, "messages"), json={"body": "hola"})
    assert before.status_code == 409
    assert before.json()["detail"]["code"] == "not_taken"
    await ana_client.post(_url(conversation, "take-control"), json={})
    other = await bruno_client.post(_url(conversation, "messages"), json={"body": "hola"})
    assert other.status_code == 409
    assert other.json()["detail"] == {
        "code": "not_holder",
        "message": "La tiene Ana. Tomala primero.",
        "holder": "Ana",
    }
    assert (
        await ana_client.post(_url(conversation, "messages"), json={"body": "hola"})
    ).status_code == 200


async def test_only_the_holder_gives_back_finalizes_or_picks_practices(people, conversation):
    _, ana_client = people["ana"]
    _, bruno_client = people["bruno"]
    await ana_client.post(_url(conversation, "take-control"), json={})
    refused = [
        await bruno_client.post(_url(conversation, "return-control")),
        await bruno_client.post(_url(conversation, "finalize"), json={"outcome": "discarded"}),
        await bruno_client.post(
            _url(conversation, "practices"), json={"choices": [], "removed": [], "remember": []}
        ),
    ]
    assert [r.status_code for r in refused] == [409, 409, 409]
    assert {r.json()["detail"]["code"] for r in refused} == {"not_holder"}


async def test_taking_away_needs_the_holder_the_panel_showed(people, sessionmaker, conversation):
    ana, ana_client = people["ana"]
    bruno, bruno_client = people["bruno"]
    await ana_client.post(_url(conversation, "take-control"), json={})
    stale = await bruno_client.post(
        _url(conversation, "take-control"), json={"expected_holder": None}
    )
    assert stale.status_code == 409
    assert stale.json()["detail"]["code"] == "holder_changed"
    taken = await bruno_client.post(
        _url(conversation, "take-control"), json={"expected_holder": str(ana.id)}
    )
    assert taken.status_code == 200
    assert await _state(sessionmaker, conversation.id) == (TAKEN, bruno.id)
    lost = await ana_client.post(_url(conversation, "messages"), json={"body": "hola"})
    assert lost.json()["detail"]["holder"] == "Bruno"


async def test_giving_back_releases_the_holder(people, sessionmaker, conversation):
    _, ana_client = people["ana"]
    await ana_client.post(_url(conversation, "take-control"), json={})
    assert (await ana_client.post(_url(conversation, "return-control"))).status_code == 200
    state, holder = await _state(sessionmaker, conversation.id)
    assert state != TAKEN
    assert holder is None


async def test_bearer_cannot_take_or_write(client_factory, conversation):
    bearer = client_factory(Authorization=f"Bearer {ADMIN_TOKEN}")
    assert (await bearer.post(_url(conversation, "take-control"))).status_code == 403
    response = await bearer.post(_url(conversation, "messages"), json={"body": "hola"})
    assert response.status_code == 403


async def test_taken_before_holders_existed_is_anyones(people, sessionmaker, conversation):
    _, bruno_client = people["bruno"]
    async with sessionmaker() as session, session.begin():
        row = await session.get(Conversation, conversation.id)
        row.state = TAKEN  # no holder: taken before ADR 0085
    assert (await bruno_client.post(_url(conversation, "return-control"))).status_code == 200


class FakeWhatsApp:
    async def send_text(self, to: str, body: str) -> str:
        return f"wamid.test.{uuid.uuid4().hex}"


async def test_each_human_message_records_its_author(people, sessionmaker, conversation):
    ana, ana_client = people["ana"]
    await ana_client.post(_url(conversation, "take-control"), json={})
    await ana_client.post(_url(conversation, "messages"), json={"body": "Hola, soy Ana."})
    async with sessionmaker() as session, session.begin():
        item = (await session.execute(select(OutboxItem))).scalars().one()
        payload = dict(item.payload)
        await session.delete(item)
    assert payload["operator_id"] == str(ana.id)
    worker = OutboxWorker(sessionmaker, Settings(_env_file=None), FakeWhatsApp())
    await worker._send_text(-1, payload)
    async with sessionmaker() as session:
        sent = (await session.execute(select(Message))).scalars().one()
    assert sent.operator_id == ana.id
    messages = (await ana_client.get(_url(conversation, "messages"))).json()
    assert messages[-1]["author"] == {"id": str(ana.id), "display_name": "Ana"}


async def test_awaiting_reply_while_the_patient_has_the_last_word(
    people, sessionmaker, conversation
):
    _, ana_client = people["ana"]
    await ana_client.post(_url(conversation, "take-control"), json={})
    listed = (await ana_client.get("/admin/conversations")).json()
    assert listed[0]["awaiting_reply_since"] is None
    async with sessionmaker() as session, session.begin():
        session.add(
            Message(conversation_id=conversation.id, direction="in", type="text", content="¿hola?")
        )
    listed = (await ana_client.get("/admin/conversations")).json()
    assert listed[0]["awaiting_reply_since"] is not None
