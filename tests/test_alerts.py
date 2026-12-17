"""Failure alerts for the developers in Slack (ADR 0095): what raises one,
what is held back, what never leaves the process, and the stuck queue."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update

from app.config import Settings
from app.domain.conversation import ConversationState
from app.models import Conversation, Order, OutboxItem
from app.providers.slack import SlackChannel
from app.providers.whatsapp import WhatsAppError
from app.repositories.outbox import (
    OUTBOX_TYPE_CONVERSATION_TURN,
    OUTBOX_TYPE_SEND_TEXT,
    OUTBOX_TYPE_SLACK_ALERT,
    OutboxRepository,
)
from app.services import alerts
from app.services.alerts import QueueWatch
from app.services.desk import templates
from app.services.desk.engine import DeskEngine
from app.services.extraction import ExtractionError
from app.services.handoff import enqueue_reply
from app.workers.outbox import OutboxWorker

PHONE = "5491130799821"


def _settings(**overrides) -> Settings:
    values = {
        "environment": "staging",
        "slack_bot_token": "xoxb-test",
        "slack_alerts_channel": "C0ALERTS",
        "admin_ui_public_url": "https://panel.test/admin-ui/",
    }
    return Settings(_env_file=None, **{**values, **overrides})


class FakeSlack:
    def __init__(self) -> None:
        self.posts: list[str] = []

    def enabled(self, channel: SlackChannel) -> bool:
        return channel is SlackChannel.ALERTS

    async def post(self, channel: SlackChannel, text: str, *, blocks=None) -> str:
        self.posts.append(text)
        return "1.0"


class RefusingWhatsApp:
    def __init__(self, meta_code: int) -> None:
        self.meta_code = meta_code

    async def send_text(self, to: str, body: str) -> str:
        raise WhatsAppError(
            f"rejected 400: (#{self.meta_code})", status_code=400, meta_code=self.meta_code
        )


async def _conversation(sessionmaker, tenant) -> Conversation:
    async with sessionmaker() as session, session.begin():
        row = Conversation(id=uuid.uuid4(), tenant_id=tenant.id, wa_phone=PHONE)
        row.state = ConversationState.COLLECTING.value
        session.add(row)
    return row


async def _run_queue(sessionmaker, worker: OutboxWorker) -> None:
    async with sessionmaker() as session, session.begin():
        items = await OutboxRepository(session).claim_due(limit=10, lease_seconds=60)
        claimed = [(i.id, i.type, dict(i.payload), i.attempts) for i in items]
    for item_id, item_type, payload, attempts in claimed:
        await worker._run(item_id, item_type, payload, attempts)


async def _alerts(sessionmaker) -> list[OutboxItem]:
    async with sessionmaker() as session:
        rows = await session.execute(
            select(OutboxItem)
            .where(OutboxItem.type == OUTBOX_TYPE_SLACK_ALERT)
            .order_by(OutboxItem.id)
        )
        return list(rows.scalars())


async def test_a_dead_turn_alerts_without_the_patient(sessionmaker, tenant):
    conversation = await _conversation(sessionmaker, tenant)
    async with sessionmaker() as session, session.begin():
        await OutboxRepository(session).enqueue(
            OUTBOX_TYPE_CONVERSATION_TURN,
            {"conversation_id": str(conversation.id), "tenant_slug": tenant.slug},
        )
        [item] = await OutboxRepository(session).claim_due(limit=1, lease_seconds=60)
        item_id = item.id
    worker = OutboxWorker(sessionmaker, _settings(), whatsapp=None)

    await worker._fail(item_id, RuntimeError(f"boom for {PHONE}, dni 30111222"), max_attempts=1)

    [alert] = await _alerts(sessionmaker)
    assert alert.conversation_id is None  # never bound: /reset keeps it, never serial
    assert alert.payload["kind"] == alerts.DEAD_LETTER
    assert alert.payload["tenant"] == tenant.slug
    assert alert.payload["conversation"] == str(conversation.id)
    assert "pasó a una persona" in alert.payload["detail"]
    assert PHONE not in alert.payload["detail"] and "30111222" not in alert.payload["detail"]


async def test_a_refused_text_alerts_but_not_past_the_24_hour_window(sessionmaker, tenant):
    conversation = await _conversation(sessionmaker, tenant)
    for code in (131047, 190):
        async with sessionmaker() as session, session.begin():
            row = await session.get(Conversation, conversation.id)
            await enqueue_reply(session, row, "hola")
        await _run_queue(
            sessionmaker, OutboxWorker(sessionmaker, _settings(), RefusingWhatsApp(code))
        )

    [alert] = await _alerts(sessionmaker)
    assert alert.payload["key"] == f"{alerts.WHATSAPP_REFUSED}:190"
    assert "token" in alert.payload["detail"].lower()


class AccountRefusedExtraction:
    async def extract_photo(self, **kwargs):
        raise ExtractionError("API error 400: credit balance is too low", account=True)


async def test_a_refused_model_account_hands_the_photo_to_a_person_and_alerts(sessionmaker, tenant):
    """Out of credits is ours, not the photo's: no «mandame otra foto», no
    unreadable order stored, the patient goes to a person and we hear it."""
    conversation = await _conversation(sessionmaker, tenant)
    engine = DeskEngine(
        sessionmaker,
        llm=None,
        knowledge_for=None,
        tables=None,
        tenants_by_slug={},
        extraction=AccountRefusedExtraction(),
        alerts=alerts.Alerts(_settings()),
    )

    await engine.process_extraction(
        {
            "conversation_id": str(conversation.id),
            "tenant_slug": tenant.slug,
            "wa_message_id": "wamid.photo",
            "media_id": "media-1",
        },
        outbox_item_id=1,
    )

    async with sessionmaker() as session:
        row = await session.get(Conversation, conversation.id)
        assert row.state == ConversationState.DERIVADO_HUMANO.value
        orders = await session.execute(select(Order).where(Order.conversation_id == row.id))
        assert orders.first() is None
        sends = await session.execute(
            select(OutboxItem).where(OutboxItem.type == OUTBOX_TYPE_SEND_TEXT)
        )
        assert [templates.HANDOFF in str(i.payload) for i in sends.scalars()] == [True]
    [alert] = await _alerts(sessionmaker)
    assert alert.payload["kind"] == alerts.MODEL_ACCOUNT
    assert alert.payload["conversation"] == str(conversation.id)
    assert "credit balance" in alert.payload["detail"]


async def test_no_channel_no_alert_rows(sessionmaker, tenant):
    conversation = await _conversation(sessionmaker, tenant)
    async with sessionmaker() as session, session.begin():
        row = await session.get(Conversation, conversation.id)
        await enqueue_reply(session, row, "hola")
    off = _settings(slack_alerts_channel="")
    await _run_queue(sessionmaker, OutboxWorker(sessionmaker, off, RefusingWhatsApp(190)))

    assert await _alerts(sessionmaker) == []


async def test_one_message_per_kind_in_the_window_then_the_count(sessionmaker, tenant):
    conversation = await _conversation(sessionmaker, tenant)
    settings, slack = _settings(), FakeSlack()
    ids = []
    for _ in range(3):
        async with sessionmaker() as session, session.begin():
            await alerts.Alerts(settings).model_account(
                session, "credit balance too low", conversation.id
            )
    for item in await _alerts(sessionmaker):
        ids.append(item.id)

    await alerts.deliver(sessionmaker, slack, settings, ids[0])
    await alerts.deliver(sessionmaker, slack, settings, ids[1])
    assert len(slack.posts) == 1
    assert "[staging] Anthropic rechaza la cuenta" in slack.posts[0]
    assert f"#/conversaciones/{conversation.id}" in slack.posts[0]

    # Past the window, the next one goes out and counts the one held back.
    async with sessionmaker() as session, session.begin():
        await session.execute(
            update(OutboxItem)
            .where(OutboxItem.id == ids[2])
            .values(created_at=datetime.now(UTC) + alerts.REPEAT_WINDOW + timedelta(minutes=1))
        )
    await alerts.deliver(sessionmaker, slack, settings, ids[2])
    assert len(slack.posts) == 2
    assert "+1 iguales" in slack.posts[1]


async def test_the_watch_says_the_queue_is_stuck_once_and_when_it_moves(sessionmaker, tenant):
    conversation = await _conversation(sessionmaker, tenant)
    async with sessionmaker() as session, session.begin():
        item = await OutboxRepository(session).enqueue(
            OUTBOX_TYPE_CONVERSATION_TURN,
            {"conversation_id": str(conversation.id), "tenant_slug": tenant.slug},
        )
        item.next_retry_at = datetime.now(UTC) - timedelta(minutes=25)
        item_id = item.id
    slack = FakeSlack()
    watch = QueueWatch(sessionmaker, _settings(), slack)

    now = datetime.now(UTC)
    await watch.check(now)
    await watch.check(now + timedelta(minutes=5))
    assert len(slack.posts) == 1
    assert "La cola está trabada" in slack.posts[0]

    async with sessionmaker() as session, session.begin():
        await session.execute(
            update(OutboxItem).where(OutboxItem.id == item_id).values(status="done")
        )
    await watch.check(now + timedelta(minutes=6))
    assert len(slack.posts) == 2
    assert "volvió a andar" in slack.posts[1]
