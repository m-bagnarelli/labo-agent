"""Repository tests against real Postgres (migrated via Alembic, see conftest)."""

import uuid

import pytest
from sqlalchemy import func, select

from app.models import Message, OutboxItem, Tenant
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import MessageRepository
from app.repositories.outbox import OutboxRepository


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
