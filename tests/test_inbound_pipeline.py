"""End-to-end pipeline against the real database: an inbound message is
persisted once (even when Meta retries) and one reply leaves through the
outbox. Since F1 the reply comes from a (faked here) LLM instead of a fixed
placeholder; the mechanics under test (dedupe, outbox cycle) are unchanged."""

import uuid

import pytest
from sqlalchemy import func, select

from app.config import Settings
from app.domain.tenant import Sede as SedeConfig
from app.domain.tenant import Tenant as TenantConfig
from app.models import Conversation, Message, OutboxItem
from app.providers.llm import LLMReply
from app.providers.whatsapp import InboundMessage, WhatsAppError
from app.repositories.tenants import TenantRepository
from app.services.inbound import InboundService
from app.workers.outbox import OutboxWorker

FAKE_REPLY = "¡Hola! Soy la respuesta de prueba del laboratorio."


class FakeLLM:
    """Always proposes the same general-query reply; counts calls."""

    def __init__(self):
        self.calls = 0

    async def converse(self, system, history, user_message, **kwargs) -> LLMReply:
        self.calls += 1
        return LLMReply(intent="consulta_general", reply_text=FAKE_REPLY)


class FakeWhatsApp:
    """Records sends; can be told to fail."""

    def __init__(self, error: Exception | None = None):
        self.sent: list[tuple[str, str]] = []
        self.error = error

    async def send_text(self, to: str, body: str) -> str:
        if self.error:
            raise self.error
        self.sent.append((to, body))
        return f"wamid.out.{len(self.sent)}"


@pytest.fixture
async def seeded_tenant(db_sessionmaker):
    """A tenant whose WhatsApp number id we can address in webhook payloads.
    Yields (tenant_db_id, phone_number_id, config)."""
    phone_number_id = f"PHONE_{uuid.uuid4().hex[:8]}"
    config = TenantConfig(
        id=f"lab-{uuid.uuid4().hex[:8]}",
        name="Laboratorio de prueba",
        wa_phone_number_id=phone_number_id,
        sedes=[
            SedeConfig(id="centro", name="Sede Centro", labwin_base_url="http://localhost:8078")
        ],
    )
    async with db_sessionmaker() as session, session.begin():
        tenant = await TenantRepository(session).sync_from_config(config)
        return tenant.id, phone_number_id, config


def make_service(db_sessionmaker, config: TenantConfig, llm=None) -> InboundService:
    return InboundService(
        db_sessionmaker,
        llm=llm or FakeLLM(),
        tenants_by_slug={config.id: config},
    )


def _inbound(phone_number_id: str, wa_message_id: str, phone: str) -> InboundMessage:
    return InboundMessage(
        wa_message_id=wa_message_id,
        from_phone=phone,
        phone_number_id=phone_number_id,
        type="text",
        text="hola",
    )


async def test_message_from_unknown_number_is_rejected(db_sessionmaker):
    service = InboundService(db_sessionmaker)
    accepted = await service.handle(
        _inbound("PHONE_NOT_CONFIGURED", f"wamid.{uuid.uuid4().hex}", "5491100000001")
    )
    assert accepted is False


async def test_inbound_persists_once_and_enqueues_one_reply(db_sessionmaker, seeded_tenant):
    _, phone_number_id, config = seeded_tenant
    wa_id = f"wamid.{uuid.uuid4().hex}"
    phone = f"54911{uuid.uuid4().int % 10**8:08d}"
    service = make_service(db_sessionmaker, config)

    assert await service.handle(_inbound(phone_number_id, wa_id, phone)) is True
    # Meta retries the exact same delivery.
    assert await service.handle(_inbound(phone_number_id, wa_id, phone)) is False

    async with db_sessionmaker() as session:
        conversation_id = await session.scalar(
            select(Conversation.id).where(Conversation.wa_phone == phone)
        )
        inbound_count = await session.scalar(
            select(func.count())
            .select_from(Message)
            .where(Message.conversation_id == conversation_id, Message.direction == "in")
        )
        queued = list(
            (
                await session.execute(
                    select(OutboxItem).where(
                        OutboxItem.payload["conversation_id"].astext == str(conversation_id)
                    )
                )
            ).scalars()
        )

    assert inbound_count == 1  # duplicate webhook did not create a second row
    assert len(queued) == 1  # ...nor a second reply
    assert queued[0].payload["body"] == FAKE_REPLY


async def test_outbox_worker_sends_reply_and_logs_outbound_message(
    db_sessionmaker, seeded_tenant
):
    _, phone_number_id, config = seeded_tenant
    phone = f"54911{uuid.uuid4().int % 10**8:08d}"
    await make_service(db_sessionmaker, config).handle(
        _inbound(phone_number_id, f"wamid.{uuid.uuid4().hex}", phone)
    )

    whatsapp = FakeWhatsApp()
    worker = OutboxWorker(db_sessionmaker, Settings(_env_file=None), whatsapp)
    # The worker drains every due item, including ones left by other tests, so
    # assertions below count only what was sent to this conversation's phone.
    await worker.run_once(batch_size=100)

    assert [s for s in whatsapp.sent if s[0] == phone] == [(phone, FAKE_REPLY)]

    async with db_sessionmaker() as session:
        conversation_id = await session.scalar(
            select(Conversation.id).where(Conversation.wa_phone == phone)
        )
        outbound = list(
            (
                await session.execute(
                    select(Message).where(
                        Message.conversation_id == conversation_id, Message.direction == "out"
                    )
                )
            ).scalars()
        )
        pending = await session.scalar(
            select(func.count())
            .select_from(OutboxItem)
            .where(
                OutboxItem.payload["conversation_id"].astext == str(conversation_id),
                OutboxItem.status == "pending",
            )
        )

    assert len(outbound) == 1
    assert outbound[0].content == FAKE_REPLY
    assert outbound[0].source == "agent"  # written by the agent, propagated via payload
    assert pending == 0

    # Re-running the worker must not send this reply twice.
    await worker.run_once(batch_size=100)
    assert len([s for s in whatsapp.sent if s[0] == phone]) == 1


async def test_permanent_send_failure_dead_letters_without_retry(db_sessionmaker, seeded_tenant):
    _, phone_number_id, config = seeded_tenant
    phone = f"54911{uuid.uuid4().int % 10**8:08d}"
    await make_service(db_sessionmaker, config).handle(
        _inbound(phone_number_id, f"wamid.{uuid.uuid4().hex}", phone)
    )

    whatsapp = FakeWhatsApp(error=WhatsAppError("invalid recipient", status_code=400))
    worker = OutboxWorker(db_sessionmaker, Settings(_env_file=None), whatsapp)
    await worker.run_once(batch_size=100)

    async with db_sessionmaker() as session:
        conversation_id = await session.scalar(
            select(Conversation.id).where(Conversation.wa_phone == phone)
        )
        item = (
            await session.execute(
                select(OutboxItem).where(
                    OutboxItem.payload["conversation_id"].astext == str(conversation_id)
                )
            )
        ).scalar_one()

    assert item.status == "failed"  # non-retryable → straight to dead letter
    assert "invalid recipient" in item.last_error


async def test_transient_send_failure_is_retried(db_sessionmaker, seeded_tenant):
    _, phone_number_id, config = seeded_tenant
    phone = f"54911{uuid.uuid4().int % 10**8:08d}"
    await make_service(db_sessionmaker, config).handle(
        _inbound(phone_number_id, f"wamid.{uuid.uuid4().hex}", phone)
    )

    whatsapp = FakeWhatsApp(error=WhatsAppError("rate limited", status_code=429, retryable=True))
    worker = OutboxWorker(db_sessionmaker, Settings(_env_file=None), whatsapp)
    await worker.run_once(batch_size=100)

    async with db_sessionmaker() as session:
        conversation_id = await session.scalar(
            select(Conversation.id).where(Conversation.wa_phone == phone)
        )
        item = (
            await session.execute(
                select(OutboxItem).where(
                    OutboxItem.payload["conversation_id"].astext == str(conversation_id)
                )
            )
        ).scalar_one()

    assert item.status == "pending"  # still queued
    assert item.attempts == 1
