"""Texts that WhatsApp does not take (ADR 0093): the operator's message is
checked before it is queued, a long agent text goes in pieces, and a text
that dies in the queue shows in the thread — the agent's also derives."""

import uuid

import pytest
from conftest import login, make_operator
from sqlalchemy import select

from app.config import Settings
from app.domain.conversation import ConversationState
from app.models import Conversation, Message, OutboxItem, Request
from app.providers.whatsapp import MAX_TEXT_LENGTH, WhatsAppError
from app.repositories.outbox import OutboxRepository
from app.services.desk import choices as options
from app.services.handoff import enqueue_reply, split_text
from app.workers.outbox import OutboxWorker

TAKEN = ConversationState.CONTROLADO_POR_HUMANO.value
DERIVED = ConversationState.DERIVADO_HUMANO.value
COLLECTING = ConversationState.COLLECTING.value


class RefusingWhatsApp:
    """Meta past the 24 h window: every text is refused for good."""

    async def send_text(self, to: str, body: str) -> str:
        raise WhatsAppError(
            "rejected 400: (#131047) Re-engagement message",
            status_code=400,
            meta_code=131047,
            meta_detail="More than 24 hours have passed since the customer last replied.",
        )


async def _conversation(sessionmaker, tenant, state: str) -> Conversation:
    async with sessionmaker() as session, session.begin():
        row = Conversation(id=uuid.uuid4(), tenant_id=tenant.id, wa_phone="5490000000001")
        row.state = state
        session.add(row)
    return row


async def _run_queue(sessionmaker, whatsapp) -> None:
    """Claim and run every due item once, as the worker loop would."""
    worker = OutboxWorker(sessionmaker, Settings(_env_file=None), whatsapp)
    async with sessionmaker() as session, session.begin():
        items = await OutboxRepository(session).claim_due(limit=10, lease_seconds=60)
        claimed = [(i.id, i.type, dict(i.payload), i.attempts) for i in items]
    for item_id, item_type, payload, attempts in claimed:
        await worker._run(item_id, item_type, payload, attempts)


async def _pending_sends(sessionmaker) -> list[OutboxItem]:
    async with sessionmaker() as session:
        return list(
            (
                await session.execute(
                    select(OutboxItem).where(OutboxItem.status == "pending").order_by(OutboxItem.id)
                )
            ).scalars()
        )


@pytest.fixture
async def ana(client_factory, sessionmaker, tenant):
    operator = await make_operator(sessionmaker, tenant, "ana.op")
    client = client_factory()
    await login(client, "ana.op")
    return operator, client


async def test_the_operator_message_has_text_and_fits(ana, sessionmaker, tenant):
    _, client = ana
    conversation = await _conversation(sessionmaker, tenant, DERIVED)
    url = f"/admin/conversations/{conversation.id}/messages"
    await client.post(f"/admin/conversations/{conversation.id}/take-control", json={})

    blank = await client.post(url, json={"body": "  \n "})
    assert blank.status_code == 422
    assert blank.json()["detail"]["code"] == "empty_message"

    too_long = await client.post(url, json={"body": "a" * (MAX_TEXT_LENGTH + 1)})
    assert too_long.status_code == 422
    assert too_long.json()["detail"]["code"] == "message_too_long"
    assert await _pending_sends(sessionmaker) == []

    fits = await client.post(url, json={"body": "  " + "a" * MAX_TEXT_LENGTH + "\n"})
    assert fits.status_code == 200
    [item] = await _pending_sends(sessionmaker)
    assert item.payload["body"] == "a" * MAX_TEXT_LENGTH


async def test_a_dead_agent_text_derives_without_telling_the_patient(ana, sessionmaker, tenant):
    _, client = ana
    conversation = await _conversation(sessionmaker, tenant, COLLECTING)
    async with sessionmaker() as session, session.begin():
        session.add(
            Request(
                id=uuid.uuid4(),
                conversation_id=conversation.id,
                tenant_id=tenant.id,
                status=COLLECTING,
                kind="estudio_sin_orden",
            )
        )
        row = await session.get(Conversation, conversation.id)
        await enqueue_reply(session, row, "¿Con qué obra social te atendés?")

    await _run_queue(sessionmaker, RefusingWhatsApp())

    async with sessionmaker() as session:
        row = await session.get(Conversation, conversation.id)
        request = (await session.execute(select(Request))).scalars().one()
        [logged] = (await session.execute(select(Message))).scalars().all()
        [dead] = (await session.execute(select(OutboxItem))).scalars().all()
    assert row.state == DERIVED
    # Closed: giving the thread back must not resume a question they never saw.
    assert request.status == "HUMAN"
    assert dead.status == "failed"
    # Nothing new for the patient: the channel to them is what failed.
    assert await _pending_sends(sessionmaker) == []
    assert (logged.direction, logged.type, logged.source) == ("out", "undelivered", "agent")

    [shown] = (await client.get(f"/admin/conversations/{conversation.id}/messages")).json()
    assert shown["content"] == "¿Con qué obra social te atendés?"
    assert "24 h" in shown["undelivered_reason"]
    queue = (await client.get("/admin/conversations")).json()
    assert queue[0]["last_message"] is None


async def test_a_dead_operator_text_shows_and_the_thread_stays_theirs(ana, sessionmaker, tenant):
    operator, client = ana
    conversation = await _conversation(sessionmaker, tenant, DERIVED)
    await client.post(f"/admin/conversations/{conversation.id}/take-control", json={})
    await client.post(f"/admin/conversations/{conversation.id}/messages", json={"body": "Hola"})

    await _run_queue(sessionmaker, RefusingWhatsApp())

    async with sessionmaker() as session:
        row = await session.get(Conversation, conversation.id)
    assert (row.state, row.controlled_by_operator_id) == (TAKEN, operator.id)
    [shown] = (await client.get(f"/admin/conversations/{conversation.id}/messages")).json()
    assert (shown["type"], shown["source"], shown["content"]) == ("undelivered", "human", "Hola")
    assert shown["author"]["id"] == str(operator.id)
    assert "24 h" in shown["undelivered_reason"]


def test_a_long_text_is_cut_at_its_breaks():
    paragraph = "Una oración de prueba. " * 100  # 2300 characters
    body = f"{paragraph.strip()}\n\n{paragraph.strip()}"
    pieces = split_text(body)
    assert pieces == [paragraph.strip(), paragraph.strip()]
    assert split_text("corto") == ["corto"]
    no_breaks = "a" * (MAX_TEXT_LENGTH + 10)
    assert split_text(no_breaks) == ["a" * MAX_TEXT_LENGTH, "a" * 10]
    sentences = split_text("Hola. " * 1000)
    assert len(sentences) == 2
    assert all(len(p) <= MAX_TEXT_LENGTH and p.rstrip().endswith(".") for p in sentences)
    assert " ".join(p.strip() for p in sentences) == ("Hola. " * 1000).strip()


async def test_a_long_agent_text_goes_in_order_with_the_options_last(sessionmaker, tenant):
    conversation = await _conversation(sessionmaker, tenant, COLLECTING)
    offered = options.has_order()
    body = "Primera parte. " * 200 + "\n\n" + "Segunda parte. " * 200  # 3000 + 3000
    async with sessionmaker() as session, session.begin():
        row = await session.get(Conversation, conversation.id)
        await enqueue_reply(session, row, body, choices=offered.to_payload())
    items = await _pending_sends(sessionmaker)
    assert len(items) == 2
    assert [("choices" in i.payload) for i in items] == [False, True]
    assert all(len(i.payload["body"]) <= MAX_TEXT_LENGTH for i in items)
    last = items[-1].payload["body"]
    assert len(options.fallback_text(last, offered)) <= MAX_TEXT_LENGTH
