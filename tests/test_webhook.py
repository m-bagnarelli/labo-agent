"""Webhook endpoint: verification handshake, signature check, payload parsing."""

import hashlib
import hmac
import json

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.providers.whatsapp import parse_webhook, verify_signature

APP_SECRET = "test-app-secret"
VERIFY_TOKEN = "test-verify-token"


def _settings() -> Settings:
    return Settings(
        _env_file=None, wa_app_secret=APP_SECRET, wa_verify_token=VERIFY_TOKEN, sentry_dsn=""
    )


def _signed(body: bytes) -> dict[str, str]:
    digest = hmac.new(APP_SECRET.encode(), body, hashlib.sha256).hexdigest()
    return {"X-Hub-Signature-256": f"sha256={digest}", "Content-Type": "application/json"}


TEXT_PAYLOAD = {
    "entry": [
        {
            "changes": [
                {
                    "value": {
                        "metadata": {"phone_number_id": "PHONE_ID_1"},
                        "messages": [
                            {
                                "id": "wamid.ABC",
                                "from": "5491133334444",
                                "type": "text",
                                "text": {"body": "hola, quiero sacar un turno"},
                            }
                        ],
                    }
                }
            ]
        }
    ]
}


def test_verification_handshake_echoes_challenge():
    client = TestClient(create_app(_settings()))
    response = client.get(
        "/webhook/whatsapp",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": VERIFY_TOKEN,
            "hub.challenge": "1234567890",
        },
    )
    assert response.status_code == 200
    assert response.text == "1234567890"


def test_verification_rejects_wrong_token():
    client = TestClient(create_app(_settings()))
    response = client.get(
        "/webhook/whatsapp",
        params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "x"},
    )
    assert response.status_code == 403


def test_receive_rejects_bad_signature():
    client = TestClient(create_app(_settings()))
    body = json.dumps(TEXT_PAYLOAD).encode()
    response = client.post(
        "/webhook/whatsapp",
        content=body,
        headers={"X-Hub-Signature-256": "sha256=deadbeef", "Content-Type": "application/json"},
    )
    assert response.status_code == 403


def test_receive_accepts_signed_payload_and_schedules_handling(monkeypatch):
    app = create_app(_settings())
    handled = []

    class FakeInbound:
        async def handle(self, message):
            handled.append(message)
            return True

    with TestClient(app) as client:
        app.state.inbound = FakeInbound()
        body = json.dumps(TEXT_PAYLOAD).encode()
        response = client.post("/webhook/whatsapp", content=body, headers=_signed(body))

    assert response.status_code == 200
    assert len(handled) == 1
    assert handled[0].wa_message_id == "wamid.ABC"
    assert handled[0].text == "hola, quiero sacar un turno"


def test_status_callbacks_are_ignored_but_answered_200():
    app = create_app(_settings())
    handled = []

    class FakeInbound:
        async def handle(self, message):
            handled.append(message)

    status_payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "metadata": {"phone_number_id": "PHONE_ID_1"},
                            "statuses": [{"id": "wamid.X", "status": "delivered"}],
                        }
                    }
                ]
            }
        ]
    }
    with TestClient(app) as client:
        app.state.inbound = FakeInbound()
        body = json.dumps(status_payload).encode()
        response = client.post("/webhook/whatsapp", content=body, headers=_signed(body))

    assert response.status_code == 200
    assert handled == []


def test_deployed_webhook_refuses_to_run_without_app_secret():
    """A public URL with no signing secret would accept forged payloads."""
    settings = Settings(_env_file=None, environment="staging", wa_app_secret="", sentry_dsn="")
    client = TestClient(create_app(settings))
    response = client.post("/webhook/whatsapp", json=TEXT_PAYLOAD)
    assert response.status_code == 403


def test_local_development_may_skip_signature_check():
    settings = Settings(_env_file=None, environment="local", wa_app_secret="", sentry_dsn="")
    app = create_app(settings)
    handled = []

    class FakeInbound:
        async def handle(self, message):
            handled.append(message)

    with TestClient(app) as client:
        app.state.inbound = FakeInbound()
        response = client.post("/webhook/whatsapp", json=TEXT_PAYLOAD)

    assert response.status_code == 200
    assert len(handled) == 1


def test_verify_signature_helper():
    body = b'{"a":1}'
    digest = hmac.new(APP_SECRET.encode(), body, hashlib.sha256).hexdigest()
    assert verify_signature(APP_SECRET, body, f"sha256={digest}")
    assert not verify_signature(APP_SECRET, body, "sha256=nope")
    assert not verify_signature(APP_SECRET, body, None)
    assert not verify_signature(APP_SECRET, body, digest)  # missing prefix


def test_parse_webhook_extracts_image_media_id():
    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "metadata": {"phone_number_id": "PHONE_ID_1"},
                            "messages": [
                                {
                                    "id": "wamid.IMG",
                                    "from": "5491199998888",
                                    "type": "image",
                                    "image": {"id": "media-123", "mime_type": "image/jpeg"},
                                }
                            ],
                        }
                    }
                ]
            }
        ]
    }
    messages = parse_webhook(payload)
    assert len(messages) == 1
    assert messages[0].type == "image"
    assert messages[0].media_id == "media-123"
    assert messages[0].text is None
