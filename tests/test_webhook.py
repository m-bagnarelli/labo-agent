"""`/webhook/whatsapp`: Meta's handshake, the signature check, and the ingest
it feeds (ADR 0061, 0089): a retried delivery stores one message and one
turn, and a number no laboratory holds is ignored.

The app runs without its lifespan, as in the rest of the suite: no outbox
worker, so nothing here reaches Meta or the model. The ingest the lifespan
would build is wired by hand.
"""

import hashlib
import hmac
import json
import uuid

import httpx
import pytest
from sqlalchemy import func, select

from app.config import Settings
from app.main import create_app
from app.models import Conversation, Message, OutboxItem, WhatsAppNumber
from app.services.ingest import IngestService

URL = "/webhook/whatsapp"
APP_SECRET = "test-app-secret"
VERIFY_TOKEN = "test-verify-token"
PHONE_NUMBER_ID = "100000000000001"


@pytest.fixture
def signed_app(database_url, sessionmaker):
    """The app as staging runs it: an app secret and a verify token."""
    settings = Settings(
        database_url=database_url,
        environment="staging",
        wa_app_secret=APP_SECRET,
        wa_verify_token=VERIFY_TOKEN,
        dry_run=True,
        _env_file=None,
    )
    application = create_app(settings)
    application.state.settings = settings
    application.state.sessionmaker = sessionmaker
    application.state.ingest = IngestService(
        sessionmaker, debounce_seconds=2.0, max_wait_seconds=8.0
    )
    return application


@pytest.fixture
async def meta(signed_app):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=signed_app), base_url="http://test"
    ) as client:
        yield client


@pytest.fixture
async def number(sessionmaker, tenant) -> WhatsAppNumber:
    async with sessionmaker() as session, session.begin():
        row = WhatsAppNumber(id=uuid.uuid4(), phone_number_id=PHONE_NUMBER_ID, tenant_id=tenant.id)
        session.add(row)
    return row


def _payload(wa_message_id: str, phone_number_id: str = PHONE_NUMBER_ID) -> bytes:
    return json.dumps(
        {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "changes": [
                        {
                            "field": "messages",
                            "value": {
                                "metadata": {"phone_number_id": phone_number_id},
                                "messages": [
                                    {
                                        "id": wa_message_id,
                                        "from": "5493510000001",
                                        "type": "text",
                                        "text": {"body": "hola"},
                                    }
                                ],
                            },
                        }
                    ]
                }
            ],
        }
    ).encode()


def _signature(body: bytes, secret: str = APP_SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


async def _post(client, body: bytes, signature: str | None):
    headers = {"Content-Type": "application/json"}
    if signature is not None:
        headers["X-Hub-Signature-256"] = signature
    return await client.post(URL, content=body, headers=headers)


async def _stored(sessionmaker) -> tuple[int, int, int]:
    """Conversations, messages and pending turns in the database."""
    async with sessionmaker() as session:
        conversations = await session.scalar(select(func.count()).select_from(Conversation))
        messages = await session.scalar(select(func.count()).select_from(Message))
        turns = await session.scalar(
            select(func.count())
            .select_from(OutboxItem)
            .where(OutboxItem.type == "conversation_turn", OutboxItem.status == "pending")
        )
    return conversations, messages, turns


async def test_no_app_secret_outside_local_refuses_everything(client_factory, sessionmaker, number):
    # The suite's app: environment "test" and no app secret.
    body = _payload("wamid.sin-secreto")
    response = await _post(client_factory(), body, _signature(body))
    assert response.status_code == 403
    assert await _stored(sessionmaker) == (0, 0, 0)


@pytest.mark.parametrize(
    "signature",
    [
        pytest.param(None, id="missing"),
        pytest.param("sha256=" + "0" * 64, id="wrong"),
        pytest.param(_signature(_payload("wamid.firmado"), "otro-secreto"), id="other-secret"),
        pytest.param(_signature(_payload("wamid.otro")), id="other-body"),
        pytest.param(_signature(_payload("wamid.firmado")).removeprefix("sha256="), id="no-prefix"),
    ],
)
async def test_bad_signature_is_refused(meta, sessionmaker, number, signature):
    response = await _post(meta, _payload("wamid.firmado"), signature)
    assert response.status_code == 403
    assert await _stored(sessionmaker) == (0, 0, 0)


async def test_signed_message_is_stored_with_its_turn(meta, sessionmaker, number):
    body = _payload("wamid.firmado")
    response = await _post(meta, body, _signature(body))
    assert response.status_code == 200
    assert await _stored(sessionmaker) == (1, 1, 1)


async def test_a_retried_delivery_stores_one_message_and_one_turn(meta, sessionmaker, number):
    body = _payload("wamid.repetido")
    first = await _post(meta, body, _signature(body))
    again = await _post(meta, body, _signature(body))
    assert (first.status_code, again.status_code) == (200, 200)
    assert await _stored(sessionmaker) == (1, 1, 1)
    async with sessionmaker() as session:
        stored = await session.scalar(select(Message.wa_message_id))
    assert stored == "wamid.repetido"


async def test_a_number_no_laboratory_holds_is_ignored(meta, sessionmaker, number):
    body = _payload("wamid.ajeno", phone_number_id="999999999999999")
    response = await _post(meta, body, _signature(body))
    assert response.status_code == 200  # Meta must not retry it
    assert await _stored(sessionmaker) == (0, 0, 0)


async def test_status_callbacks_are_accepted(meta, sessionmaker):
    body = json.dumps(
        {"entry": [{"changes": [{"value": {"statuses": [{"id": "wamid.x", "status": "read"}]}}]}]}
    ).encode()
    assert (await _post(meta, body, _signature(body))).status_code == 200
    assert await _stored(sessionmaker) == (0, 0, 0)


def _handshake(token: str) -> dict:
    return {"hub.mode": "subscribe", "hub.verify_token": token, "hub.challenge": "1158201444"}


async def test_handshake_echoes_the_challenge_with_the_right_token(meta):
    response = await meta.get(URL, params=_handshake(VERIFY_TOKEN))
    assert response.status_code == 200
    assert response.text == "1158201444"


async def test_handshake_refuses_a_wrong_token(meta):
    response = await meta.get(URL, params=_handshake("otro-token"))
    assert response.status_code == 403
    assert "1158201444" not in response.text
    missing = await meta.get(URL, params={"hub.mode": "subscribe", "hub.challenge": "1158201444"})
    assert missing.status_code == 403


async def test_handshake_refuses_everything_without_a_configured_token(client_factory):
    # The suite's app has no verify token: an empty one must not match.
    response = await client_factory().get(URL, params=_handshake(""))
    assert response.status_code == 403
