"""Meta WhatsApp Business Cloud API client.

Single gateway to WhatsApp: nothing else in the app talks to Meta directly.
Media download and document sending land in later phases (F2/F4); the send
methods here already funnel through one request helper so adding them is
additive.
"""

import hashlib
import hmac
from dataclasses import dataclass

import httpx
import structlog

log = structlog.get_logger(__name__)


@dataclass(frozen=True)
class InboundMessage:
    """One message extracted from a webhook payload."""

    wa_message_id: str
    from_phone: str
    phone_number_id: str  # identifies which of our numbers received it → tenant
    type: str  # text | image | audio | ...
    text: str | None = None
    media_id: str | None = None


def parse_webhook(payload: dict) -> list[InboundMessage]:
    """Extract messages from a Cloud API webhook payload.

    Status updates (delivered/read receipts) and unknown shapes yield nothing:
    Meta sends many notifications we do not act on, and a malformed entry must
    never break the batch.
    """
    messages: list[InboundMessage] = []
    for entry in payload.get("entry", []):
        for change in entry.get("changes", []):
            value = change.get("value", {})
            phone_number_id = value.get("metadata", {}).get("phone_number_id", "")
            for raw in value.get("messages", []):
                msg_type = raw.get("type", "unknown")
                media = raw.get(msg_type) if isinstance(raw.get(msg_type), dict) else {}
                messages.append(
                    InboundMessage(
                        wa_message_id=raw.get("id", ""),
                        from_phone=raw.get("from", ""),
                        phone_number_id=phone_number_id,
                        type=msg_type,
                        text=raw.get("text", {}).get("body") if msg_type == "text" else None,
                        media_id=media.get("id") if media else None,
                    )
                )
    return [m for m in messages if m.wa_message_id and m.from_phone]


class WhatsAppError(RuntimeError):
    """Raised when the Cloud API rejects a request. Retryable errors carry
    retryable=True so the outbox worker can back off instead of dead-lettering."""

    def __init__(self, message: str, *, status_code: int | None = None, retryable: bool = False):
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


def to_sendable_phone(wa_id: str) -> str:
    """Convert a WhatsApp id into the number Meta accepts as a send recipient.

    Argentine mobile WhatsApp ids carry a `9` between the country code and the
    area code that is not part of the dialable number: an inbound message from
    +54 11 3079-9821 arrives as `5491130799821`, and sending back to that exact
    string is rejected. Meta expects `541130799821`.

    The id is still what identifies the person, so conversations keep storing
    the original; only the outbound recipient is normalized.
    """
    if wa_id.startswith("549") and len(wa_id) == 13 and wa_id.isdigit():
        return "54" + wa_id[3:]
    return wa_id


def verify_signature(app_secret: str, raw_body: bytes, header_value: str | None) -> bool:
    """Validate Meta's X-Hub-Signature-256 header against the raw request body."""
    if not header_value or not header_value.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header_value.removeprefix("sha256="))


class WhatsAppProvider:
    """Outbound calls to the Cloud API for a single phone number id."""

    def __init__(
        self,
        access_token: str,
        phone_number_id: str,
        api_version: str = "v21.0",
        client: httpx.AsyncClient | None = None,
    ):
        self._access_token = access_token
        self._phone_number_id = phone_number_id
        self._base_url = f"https://graph.facebook.com/{api_version}"
        self._client = client

    async def _post(self, path: str, payload: dict) -> dict:
        url = f"{self._base_url}/{path}"
        headers = {"Authorization": f"Bearer {self._access_token}"}
        client = self._client or httpx.AsyncClient(timeout=15.0)
        try:
            response = await client.post(url, json=payload, headers=headers)
        except httpx.RequestError as exc:  # network trouble: worth retrying
            raise WhatsAppError(f"request failed: {exc}", retryable=True) from exc
        finally:
            if self._client is None:
                await client.aclose()

        if response.status_code >= 500 or response.status_code == 429:
            raise WhatsAppError(
                f"upstream error {response.status_code}: {response.text}",
                status_code=response.status_code,
                retryable=True,
            )
        if response.status_code >= 400:
            raise WhatsAppError(
                f"rejected {response.status_code}: {response.text}",
                status_code=response.status_code,
            )
        return response.json()

    async def send_text(self, to: str, body: str) -> str:
        """Send a plain text message. `to` is the WhatsApp id as received;
        it is normalized for Meta. Returns the WhatsApp message id."""
        recipient = to_sendable_phone(to)
        data = await self._post(
            f"{self._phone_number_id}/messages",
            {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": recipient,
                "type": "text",
                "text": {"preview_url": False, "body": body},
            },
        )
        wa_message_id = data.get("messages", [{}])[0].get("id", "")
        log.info("whatsapp.sent", to=recipient, wa_message_id=wa_message_id)
        return wa_message_id

    async def mark_read(self, wa_message_id: str) -> None:
        await self._post(
            f"{self._phone_number_id}/messages",
            {"messaging_product": "whatsapp", "status": "read", "message_id": wa_message_id},
        )
