"""Repository tests against real Postgres (migrated via Alembic, see conftest)."""

import uuid

import pytest
from sqlalchemy import func, select

from app.models import Message, Order, OutboxItem, Sede, Tenant
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import MessageRepository
from app.repositories.orders import OrderRepository
from app.repositories.outbox import OutboxRepository
from app.repositories.tenants import TenantRepository

from app.domain.tenant import Tenant as TenantConfig
from app.domain.tenant import Sede as SedeConfig


@pytest.fixture
async def tenant_id(db_sessionmaker) -> uuid.UUID:
    async with db_sessionmaker() as session, session.begin():
        tenant = Tenant(slug=f"t-{uuid.uuid4().hex[:8]}", name="Test Lab")
        session.add(tenant)
        await session.flush()
        return tenant.id


@pytest.fixture
async def conversation_id(db_sessionmaker, tenant_id) -> uuid.UUID:
    async with db_sessionmaker() as session, session.begin():
        conv = await ConversationRepository(session).get_or_create(tenant_id, "5491100000000")
        return conv.id


async def test_get_or_create_is_idempotent(db_sessionmaker, tenant_id):
    phone = "5491111111111"
    async with db_sessionmaker() as session, session.begin():
        first = await ConversationRepository(session).get_or_create(tenant_id, phone)
    async with db_sessionmaker() as session, session.begin():
        second = await ConversationRepository(session).get_or_create(tenant_id, phone)
    assert first.id == second.id


async def test_inbound_dedupe_by_wa_message_id(db_sessionmaker, conversation_id):
    wa_id = f"wamid.{uuid.uuid4().hex}"

    async with db_sessionmaker() as session, session.begin():
        inserted = await MessageRepository(session).insert_inbound_deduped(
            conversation_id, wa_id, "text", "hola"
        )
    assert inserted is not None

    # Meta retries the webhook → same wa_message_id must be a no-op.
    async with db_sessionmaker() as session, session.begin():
        duplicate = await MessageRepository(session).insert_inbound_deduped(
            conversation_id, wa_id, "text", "hola"
        )
    assert duplicate is None

    async with db_sessionmaker() as session:
        count = await session.scalar(
            select(func.count()).select_from(Message).where(Message.wa_message_id == wa_id)
        )
    assert count == 1


async def test_outbox_claim_is_exclusive(db_sessionmaker):
    async with db_sessionmaker() as session, session.begin():
        item = await OutboxRepository(session).enqueue("wa_send_text", {"to": "x", "body": "hi"})
        item_id = item.id

    # Two concurrent consumers: the second must not see the row the first locked.
    async with db_sessionmaker() as s1, s1.begin():
        claimed_1 = await OutboxRepository(s1).claim_due(limit=100)
        ids_1 = {i.id for i in claimed_1}
        assert item_id in ids_1

        async with db_sessionmaker() as s2, s2.begin():
            claimed_2 = await OutboxRepository(s2).claim_due(limit=100)
            assert ids_1.isdisjoint({i.id for i in claimed_2})

        for i in claimed_1:
            await OutboxRepository(s1).mark_done(i)

    async with db_sessionmaker() as session:
        status = await session.scalar(
            select(OutboxItem.status).where(OutboxItem.id == item_id)
        )
    assert status == "done"


async def test_outbox_retry_backoff_and_dead_letter(db_sessionmaker):
    async with db_sessionmaker() as session, session.begin():
        repo = OutboxRepository(session)
        item = await repo.enqueue("wa_send_text", {"to": "x"})

        await repo.mark_failed_attempt(item, "boom", max_attempts=3)
        assert item.status == "pending"
        assert item.attempts == 1
        first_retry_at = item.next_retry_at

        await repo.mark_failed_attempt(item, "boom", max_attempts=3)
        assert item.status == "pending"
        assert item.next_retry_at > first_retry_at  # exponential backoff

        await repo.mark_failed_attempt(item, "boom", max_attempts=3)
        assert item.status == "failed"  # dead-lettered
        assert item.last_error == "boom"


async def test_create_or_reuse_is_idempotent_by_wa_message_id(
    db_sessionmaker, conversation_id
):
    """F3.1 idempotency frontier: a retry of the same photo (same wa_message_id)
    must never produce a second order row."""
    wa_id = f"wamid.{uuid.uuid4().hex}"
    extraction = {"is_medical_order": True, "patient_full_name": "X"}

    async with db_sessionmaker() as session, session.begin():
        repo = OrderRepository(session)
        first = await repo.create_or_reuse(conversation_id, wa_id, extraction)
        second = await repo.create_or_reuse(conversation_id, wa_id, extraction)
    assert first.id == second.id

    async with db_sessionmaker() as session:
        rows = list(
            (
                await session.execute(
                    select(Order).where(
                        Order.conversation_id == conversation_id,
                        Order.wa_message_id == wa_id,
                    )
                )
            ).scalars()
        )
    assert len(rows) == 1
    assert rows[0].id == first.id
    assert rows[0].extraction == extraction


async def test_get_sede_resolves_tenant_slug_and_sede_slug(db_sessionmaker):
    """F3.3 audit wiring: the flow carries the sede config slug, but
    `labwin_writes` references `sedes.id` — the repository must bridge."""
    tenant_slug = f"t-{uuid.uuid4().hex[:8]}"
    sede_slug = "centro"
    async with db_sessionmaker() as session, session.begin():
        repo = TenantRepository(session)
        tenant = await repo.sync_from_config(
            TenantConfig(
                id=tenant_slug, name="Lab", wa_phone_number_id=None,
                sedes=[SedeConfig(id=sede_slug, name="Sede Centro",
                                  labwin_base_url="http://mock")],
            )
        )
        sede = await repo.get_sede(tenant_slug, sede_slug)
        assert sede is not None and sede.slug == sede_slug and sede.tenant_id == tenant.id
        assert await repo.get_sede(tenant_slug, "norte") is None
