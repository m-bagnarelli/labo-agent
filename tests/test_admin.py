"""/admin/* endpoints against the real database: auth (fail-closed), listing,
history, take/return control transitions, writing as a human, and the F1 exit
criterion end-to-end — take control silences the agent, return control
re-enables it."""

import uuid

import httpx
import pytest
from sqlalchemy import select

from app.config import Settings
from app.domain.conversation import ConversationState
from app.domain.tenant import Sede as SedeConfig
from app.domain.tenant import Tenant as TenantConfig
from app.main import create_app
from app.models import Conversation, LabwinWrite, Message, Order, OutboxItem, Sede, Tenant
from app.providers.llm import LLMReply
from app.providers.whatsapp import InboundMessage
from app.repositories.conversations import ConversationRepository
from app.repositories.messages import MessageRepository
from app.repositories.tenants import TenantRepository
from app.services.inbound import InboundService

ADMIN_TOKEN = "test-admin-token"


def admin_settings(**overrides) -> Settings:
    overrides.setdefault("admin_api_token", ADMIN_TOKEN)
    return Settings(_env_file=None, sentry_dsn="", **overrides)


async def admin_client(settings: Settings, db_sessionmaker) -> httpx.AsyncClient:
    """Build the app WITHOUT running its lifespan (no LLM/knowledge/outbox
    worker needed here) and wire only what the admin router reads from
    app.state, pointed at the shared test database."""
    app = create_app(settings)
    app.state.settings = settings
    app.state.sessionmaker = db_sessionmaker
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://admin.test")


def auth_headers(token: str = ADMIN_TOKEN) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
async def seeded(db_sessionmaker):
    """One tenant + one fresh conversation, ready for admin operations."""
    phone_number_id = f"PHONE_{uuid.uuid4().hex[:8]}"
    config = TenantConfig(
        id=f"lab-{uuid.uuid4().hex[:8]}",
        name="Laboratorio de prueba",
        wa_phone_number_id=phone_number_id,
        sedes=[SedeConfig(id="centro", name="Sede Centro", labwin_base_url="http://x")],
    )
    phone = f"54911{uuid.uuid4().int % 10**8:08d}"
    async with db_sessionmaker() as session, session.begin():
        tenant = await TenantRepository(session).sync_from_config(config)
        conversation = await ConversationRepository(session).get_or_create(tenant.id, phone)
        conversation_id = conversation.id
    return conversation_id, phone, phone_number_id, config


async def get_state(db_sessionmaker, conversation_id) -> str:
    async with db_sessionmaker() as session:
        return await session.scalar(
            select(Conversation.state).where(Conversation.id == conversation_id)
        )


# -- auth ---------------------------------------------------------------


async def test_missing_authorization_header_is_rejected(db_sessionmaker):
    async with await admin_client(admin_settings(), db_sessionmaker) as client:
        response = await client.get("/admin/conversations")
    assert response.status_code == 403


async def test_wrong_token_is_rejected(db_sessionmaker):
    async with await admin_client(admin_settings(), db_sessionmaker) as client:
        response = await client.get("/admin/conversations", headers=auth_headers("wrong"))
    assert response.status_code == 403


async def test_unconfigured_token_fails_closed_even_with_a_header(db_sessionmaker):
    settings = admin_settings(admin_api_token="")
    async with await admin_client(settings, db_sessionmaker) as client:
        response = await client.get("/admin/conversations", headers=auth_headers("anything"))
    assert response.status_code == 403


# -- listing & history ----------------------------------------------------


async def test_list_conversations_includes_last_message(db_sessionmaker, seeded):
    conversation_id, phone, _, _ = seeded
    async with db_sessionmaker() as session, session.begin():
        await MessageRepository(session).insert_inbound_deduped(
            conversation_id=conversation_id,
            wa_message_id=f"wamid.{uuid.uuid4().hex}",
            type="text",
            content="hola, alguien?",
        )

    async with await admin_client(admin_settings(), db_sessionmaker) as client:
        response = await client.get(
            "/admin/conversations", params={"limit": 200}, headers=auth_headers()
        )

    assert response.status_code == 200
    rows = {row["id"]: row for row in response.json()}
    assert str(conversation_id) in rows
    row = rows[str(conversation_id)]
    assert row["wa_phone"] == phone
    assert row["state"] == ConversationState.INICIO.value
    assert row["last_message"] == "hola, alguien?"


async def test_list_conversations_filters_by_state(db_sessionmaker, seeded):
    conversation_id, *_ = seeded
    async with db_sessionmaker() as session, session.begin():
        conversation = await session.get(Conversation, conversation_id)
        conversation.state = ConversationState.DERIVADO_HUMANO.value

    async with await admin_client(admin_settings(), db_sessionmaker) as client:
        response = await client.get(
            "/admin/conversations",
            params={"state": ConversationState.DERIVADO_HUMANO.value, "limit": 200},
            headers=auth_headers(),
        )

    ids = {row["id"] for row in response.json()}
    assert str(conversation_id) in ids


async def test_get_messages_returns_full_history_and_404_for_unknown(db_sessionmaker, seeded):
    conversation_id, *_ = seeded
    # Separate transactions, like production (inbound persist vs. outbound
    # send are always distinct transactions): Postgres now() is fixed per
    # transaction, so sharing one would make both messages tie on created_at.
    async with db_sessionmaker() as session, session.begin():
        await MessageRepository(session).insert_inbound_deduped(
            conversation_id=conversation_id,
            wa_message_id=f"wamid.{uuid.uuid4().hex}",
            type="text",
            content="primera",
        )
    async with db_sessionmaker() as session, session.begin():
        await MessageRepository(session).append_outbound(
            conversation_id=conversation_id, type="text", content="respuesta"
        )

    async with await admin_client(admin_settings(), db_sessionmaker) as client:
        ok = await client.get(
            f"/admin/conversations/{conversation_id}/messages", headers=auth_headers()
        )
        missing = await client.get(
            f"/admin/conversations/{uuid.uuid4()}/messages", headers=auth_headers()
        )

    assert ok.status_code == 200
    contents = [(m["direction"], m["content"]) for m in ok.json()]
    assert contents == [("in", "primera"), ("out", "respuesta")]
    sources = [(m["direction"], m["source"]) for m in ok.json()]
    # Inbound has no writer; outbound defaults to the agent.
    assert sources == [("in", None), ("out", "agent")]
    assert missing.status_code == 404


# -- queue metadata (sede, patient name, wait clock, LabWin failure) --------


async def test_queue_row_carries_sede_patient_name_and_labwin_failure(db_sessionmaker, seeded):
    """One row must tell the operator who is waiting, where, and whether the
    order needs loading by hand — all of it from a single query."""
    conversation_id, *_ = seeded
    async with db_sessionmaker() as session, session.begin():
        conversation = await session.get(Conversation, conversation_id)
        sede = await session.scalar(select(Sede).where(Sede.tenant_id == conversation.tenant_id))
        conversation.sede_id = sede.id
        order = Order(
            conversation_id=conversation_id,
            extraction={"patient_full_name": "Lucía Ferreyra", "insurer_name": "OSDE 210"},
        )
        session.add(order)
        await session.flush()
        session.add(
            LabwinWrite(
                order_id=order.id,
                sede_id=sede.id,
                endpoint="/Pacientes",
                payload={},
                response={"mensaje": "credencial vencida"},
                status_code=409,
                status="failed",
            )
        )

    async with await admin_client(admin_settings(), db_sessionmaker) as client:
        response = await client.get(
            "/admin/conversations", params={"limit": 200}, headers=auth_headers()
        )

    row = {r["id"]: r for r in response.json()}[str(conversation_id)]
    assert row["sede_name"] == "Sede Centro"
    assert row["patient_name"] == "Lucía Ferreyra"
    assert row["labwin_failed"] is True
    assert row["state_changed_at"] is not None


async def test_queue_row_without_order_has_no_patient_name_and_no_labwin_failure(
    db_sessionmaker, seeded
):
    conversation_id, *_ = seeded
    async with await admin_client(admin_settings(), db_sessionmaker) as client:
        response = await client.get(
            "/admin/conversations", params={"limit": 200}, headers=auth_headers()
        )

    row = {r["id"]: r for r in response.json()}[str(conversation_id)]
    assert row["patient_name"] is None
    assert row["labwin_failed"] is False


async def test_successful_labwin_write_does_not_flag_the_row(db_sessionmaker, seeded):
    conversation_id, *_ = seeded
    async with db_sessionmaker() as session, session.begin():
        conversation = await session.get(Conversation, conversation_id)
        sede = await session.scalar(select(Sede).where(Sede.tenant_id == conversation.tenant_id))
        order = Order(conversation_id=conversation_id, extraction={})
        session.add(order)
        await session.flush()
        session.add(
            LabwinWrite(
                order_id=order.id,
                sede_id=sede.id,
                endpoint="/Ordenes",
                payload={},
                response={},
                status_code=200,
                status="success",
            )
        )

    async with await admin_client(admin_settings(), db_sessionmaker) as client:
        response = await client.get(
            "/admin/conversations", params={"limit": 200}, headers=auth_headers()
        )

    row = {r["id"]: r for r in response.json()}[str(conversation_id)]
    assert row["labwin_failed"] is False


async def test_state_changed_at_moves_on_transition_but_not_on_a_repeat(db_sessionmaker, seeded):
    """The queue sorts by wait time, so the clock must start when the FSM
    moves — and must NOT restart when the same state is re-applied."""
    conversation_id, *_ = seeded
    repo_session = db_sessionmaker()
    async with repo_session as session, session.begin():
        conversation = await session.get(Conversation, conversation_id)
        repo = ConversationRepository(session)
        before = conversation.state_changed_at

        await repo.set_state(conversation, ConversationState.DERIVADO_HUMANO.value)
        after_move = conversation.state_changed_at
        assert after_move > before

        await repo.set_state(conversation, ConversationState.DERIVADO_HUMANO.value)
        assert conversation.state_changed_at == after_move


# -- dossier ----------------------------------------------------------------


async def test_dossier_returns_order_extraction_and_labwin_error(db_sessionmaker, seeded):
    conversation_id, *_ = seeded
    extraction = {
        "patient_full_name": "Norma Beltrán",
        "document_number": "11902554",
        "insurer_name": "PAMI",
    }
    async with db_sessionmaker() as session, session.begin():
        conversation = await session.get(Conversation, conversation_id)
        sede = await session.scalar(select(Sede).where(Sede.tenant_id == conversation.tenant_id))
        conversation.sede_id = sede.id
        order = Order(conversation_id=conversation_id, extraction=extraction)
        session.add(order)
        await session.flush()
        session.add(
            LabwinWrite(
                order_id=order.id,
                sede_id=sede.id,
                endpoint="/Ordenes",
                payload={},
                response={"mensaje": "LABWIN-409: la credencial figura vencida"},
                status_code=409,
                status="failed",
            )
        )

    async with await admin_client(admin_settings(), db_sessionmaker) as client:
        response = await client.get(
            f"/admin/conversations/{conversation_id}", headers=auth_headers()
        )

    assert response.status_code == 200
    body = response.json()
    assert body["sede_name"] == "Sede Centro"
    # Passed through verbatim: the panel maps fields to labels, not the router.
    assert body["order"]["extraction"] == extraction
    assert body["labwin_error"] == "LABWIN-409: la credencial figura vencida"


async def test_dossier_without_an_order_reports_none(db_sessionmaker, seeded):
    conversation_id, *_ = seeded
    async with await admin_client(admin_settings(), db_sessionmaker) as client:
        response = await client.get(
            f"/admin/conversations/{conversation_id}", headers=auth_headers()
        )

    assert response.status_code == 200
    assert response.json()["order"] is None
    assert response.json()["labwin_error"] is None


async def test_dossier_unknown_conversation_is_404(db_sessionmaker):
    async with await admin_client(admin_settings(), db_sessionmaker) as client:
        response = await client.get(f"/admin/conversations/{uuid.uuid4()}", headers=auth_headers())
    assert response.status_code == 404


async def test_dossier_requires_a_token(db_sessionmaker, seeded):
    conversation_id, *_ = seeded
    async with await admin_client(admin_settings(), db_sessionmaker) as client:
        response = await client.get(f"/admin/conversations/{conversation_id}")
    assert response.status_code == 403


# -- sedes ------------------------------------------------------------------


async def test_list_sedes_returns_the_branches(db_sessionmaker, seeded):
    async with await admin_client(admin_settings(), db_sessionmaker) as client:
        response = await client.get("/admin/sedes", headers=auth_headers())

    assert response.status_code == 200
    assert "Sede Centro" in {s["name"] for s in response.json()}


async def test_list_sedes_requires_a_token(db_sessionmaker):
    async with await admin_client(admin_settings(), db_sessionmaker) as client:
        response = await client.get("/admin/sedes")
    assert response.status_code == 403


# -- media ------------------------------------------------------------------


class FakeStorage:
    """Stands in for the bucket. `present` is the set of keys that exist, so a
    test can pin which extension the object was stored under."""

    def __init__(self, present: set[str] | None = None, url: str = "https://bucket.example/x"):
        self.url = url
        self.present = present if present is not None else set()
        self.probed: list[str] = []
        self.signed: list[str] = []

    async def exists(self, key: str) -> bool:
        self.probed.append(key)
        return key in self.present

    async def presigned_url(self, key: str, *, expires_in: int = 300) -> str:
        self.signed.append(key)
        return self.url


async def media_client(db_sessionmaker, storage) -> httpx.AsyncClient:
    settings = admin_settings()
    app = create_app(settings)
    app.state.settings = settings
    app.state.sessionmaker = db_sessionmaker
    app.state.storage = storage
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://admin.test")


async def add_image_message(db_sessionmaker, conversation_id, *, media_ref="meta-media-1"):
    wa_message_id = f"wamid.{uuid.uuid4().hex}"
    async with db_sessionmaker() as session, session.begin():
        message = Message(
            conversation_id=conversation_id,
            wa_message_id=wa_message_id,
            direction="in",
            type="image",
            content=None,
            media_ref=media_ref,
        )
        session.add(message)
        await session.flush()
        return message.id, wa_message_id


async def tenant_slug_of(db_sessionmaker, conversation_id) -> str:
    async with db_sessionmaker() as session:
        conversation = await session.get(Conversation, conversation_id)
        tenant = await session.get(Tenant, conversation.tenant_id)
        return tenant.slug


async def test_media_returns_a_signed_url_for_the_derived_key(db_sessionmaker, seeded):
    """media_ref holds Meta's media id, not a bucket key — the key is derived
    from tenant slug + wa_message_id, and the extension recovered by probing.

    The URL comes back as JSON, not a 302: /admin/* needs a bearer header and
    an <img> tag cannot send one, so a redirect would 403 in the browser.
    """
    conversation_id, *_ = seeded
    message_id, wa_message_id = await add_image_message(db_sessionmaker, conversation_id)
    slug = await tenant_slug_of(db_sessionmaker, conversation_id)
    stored_key = f"{slug}/{wa_message_id}.png"

    storage = FakeStorage(present={stored_key})
    async with await media_client(db_sessionmaker, storage) as client:
        response = await client.get(f"/admin/media/{message_id}", headers=auth_headers())

    assert response.status_code == 200
    assert response.json() == {"url": storage.url, "expires_in": 300}
    assert storage.signed == [stored_key]
    # Never signs Meta's media id, which is not a bucket key at all.
    assert "meta-media-1" not in "".join(storage.probed)


async def test_media_is_404_when_nothing_was_ever_uploaded(db_sessionmaker, seeded):
    """Extraction may still be running, or it failed before the upload."""
    conversation_id, *_ = seeded
    message_id, _ = await add_image_message(db_sessionmaker, conversation_id)

    async with await media_client(db_sessionmaker, FakeStorage(present=set())) as client:
        response = await client.get(f"/admin/media/{message_id}", headers=auth_headers())

    assert response.status_code == 404


async def test_media_for_a_message_without_media_is_404(db_sessionmaker, seeded):
    conversation_id, *_ = seeded
    async with db_sessionmaker() as session, session.begin():
        message = Message(
            conversation_id=conversation_id,
            wa_message_id=f"wamid.{uuid.uuid4().hex}",
            direction="in",
            type="text",
            content="hola",
            media_ref=None,
        )
        session.add(message)
        await session.flush()
        message_id = message.id

    storage = FakeStorage()
    async with await media_client(db_sessionmaker, storage) as client:
        response = await client.get(f"/admin/media/{message_id}", headers=auth_headers())

    assert response.status_code == 404
    assert storage.probed == []  # no bucket round trip for a text message


async def test_media_for_an_unknown_message_is_404(db_sessionmaker):
    async with await media_client(db_sessionmaker, FakeStorage()) as client:
        response = await client.get(f"/admin/media/{uuid.uuid4()}", headers=auth_headers())
    assert response.status_code == 404


async def test_media_without_a_configured_bucket_is_503(db_sessionmaker):
    async with await media_client(db_sessionmaker, None) as client:
        response = await client.get(f"/admin/media/{uuid.uuid4()}", headers=auth_headers())
    assert response.status_code == 503


async def test_media_requires_a_token(db_sessionmaker):
    async with await media_client(db_sessionmaker, FakeStorage()) as client:
        response = await client.get(f"/admin/media/{uuid.uuid4()}")
    assert response.status_code == 403


async def test_messages_flag_which_ones_carry_media(db_sessionmaker, seeded):
    conversation_id, *_ = seeded
    await add_image_message(db_sessionmaker, conversation_id)

    async with await admin_client(admin_settings(), db_sessionmaker) as client:
        response = await client.get(
            f"/admin/conversations/{conversation_id}/messages", headers=auth_headers()
        )

    assert [m["has_media"] for m in response.json()] == [True]


# -- take / return control ------------------------------------------------


async def test_take_control_always_succeeds_and_is_idempotent(db_sessionmaker, seeded):
    conversation_id, *_ = seeded
    async with await admin_client(admin_settings(), db_sessionmaker) as client:
        first = await client.post(
            f"/admin/conversations/{conversation_id}/take-control", headers=auth_headers()
        )
        second = await client.post(
            f"/admin/conversations/{conversation_id}/take-control", headers=auth_headers()
        )

    assert first.status_code == 200
    assert first.json()["state"] == ConversationState.CONTROLADO_POR_HUMANO.value
    assert second.status_code == 200  # CONTROLADO_POR_HUMANO is cross-cutting: always reachable
    assert await get_state(db_sessionmaker, conversation_id) == (
        ConversationState.CONTROLADO_POR_HUMANO.value
    )


async def test_return_control_from_controlled_succeeds(db_sessionmaker, seeded):
    conversation_id, *_ = seeded
    async with db_sessionmaker() as session, session.begin():
        conversation = await session.get(Conversation, conversation_id)
        conversation.state = ConversationState.CONTROLADO_POR_HUMANO.value

    async with await admin_client(admin_settings(), db_sessionmaker) as client:
        response = await client.post(
            f"/admin/conversations/{conversation_id}/return-control", headers=auth_headers()
        )

    assert response.status_code == 200
    assert response.json()["state"] == ConversationState.CONSULTA_GENERAL.value


async def test_return_control_from_non_controlled_state_is_conflict(db_sessionmaker, seeded):
    conversation_id, *_ = seeded  # starts at INICIO
    async with await admin_client(admin_settings(), db_sessionmaker) as client:
        response = await client.post(
            f"/admin/conversations/{conversation_id}/return-control", headers=auth_headers()
        )

    assert response.status_code == 409
    assert await get_state(db_sessionmaker, conversation_id) == ConversationState.INICIO.value


async def test_return_control_unknown_conversation_is_404(db_sessionmaker):
    async with await admin_client(admin_settings(), db_sessionmaker) as client:
        response = await client.post(
            f"/admin/conversations/{uuid.uuid4()}/return-control", headers=auth_headers()
        )
    assert response.status_code == 404


# -- writing as a human -----------------------------------------------------


async def test_write_as_human_enqueues_outbox_item(db_sessionmaker, seeded):
    conversation_id, phone, _, _ = seeded
    async with await admin_client(admin_settings(), db_sessionmaker) as client:
        response = await client.post(
            f"/admin/conversations/{conversation_id}/messages",
            json={"body": "Hola, te escribe Mariano del laboratorio"},
            headers=auth_headers(),
        )

    assert response.status_code == 200
    async with db_sessionmaker() as session:
        items = (
            (
                await session.execute(
                    select(OutboxItem).where(
                        OutboxItem.payload["conversation_id"].astext == str(conversation_id)
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(items) == 1
    assert items[0].payload == {
        "conversation_id": str(conversation_id),
        "to": phone,
        "body": "Hola, te escribe Mariano del laboratorio",
        "source": "human",
    }


# -- F1 exit criterion, end to end ------------------------------------------


class SilentFailLLM:
    """Fails the test loudly if the agent is ever consulted while an
    operator holds the conversation."""

    async def converse(self, system, history, user_message, **kwargs):
        raise AssertionError("LLM must not be called while CONTROLADO_POR_HUMANO")


class FixedReplyLLM:
    async def converse(self, system, history, user_message, **kwargs) -> LLMReply:
        return LLMReply(intent="consulta_general", reply_text="El agente está de vuelta")


async def test_takeover_silences_agent_then_return_control_reenables_it(db_sessionmaker, seeded):
    conversation_id, phone, phone_number_id, config = seeded

    def inbound_msg(text: str) -> InboundMessage:
        return InboundMessage(
            wa_message_id=f"wamid.{uuid.uuid4().hex}",
            from_phone=phone,
            phone_number_id=phone_number_id,
            type="text",
            text=text,
        )

    async with await admin_client(admin_settings(), db_sessionmaker) as client:
        take = await client.post(
            f"/admin/conversations/{conversation_id}/take-control", headers=auth_headers()
        )
        assert take.status_code == 200

        # While an operator holds it, the agent must stay silent — LLM never called.
        silenced_service = InboundService(
            db_sessionmaker, llm=SilentFailLLM(), tenants_by_slug={config.id: config}
        )
        accepted = await silenced_service.handle(inbound_msg("sigo esperando"))
        assert accepted is True
        assert await get_state(db_sessionmaker, conversation_id) == (
            ConversationState.CONTROLADO_POR_HUMANO.value
        )

        ret = await client.post(
            f"/admin/conversations/{conversation_id}/return-control", headers=auth_headers()
        )
        assert ret.status_code == 200
        assert ret.json()["state"] == ConversationState.CONSULTA_GENERAL.value

    # Control returned: the agent answers again.
    resumed_service = InboundService(
        db_sessionmaker, llm=FixedReplyLLM(), tenants_by_slug={config.id: config}
    )
    await resumed_service.handle(inbound_msg("¿hay alguien ahí?"))

    async with db_sessionmaker() as session:
        queued = (
            (
                await session.execute(
                    select(OutboxItem).where(
                        OutboxItem.payload["conversation_id"].astext == str(conversation_id)
                    )
                )
            )
            .scalars()
            .all()
        )
    assert any(item.payload["body"] == "El agente está de vuelta" for item in queued)
