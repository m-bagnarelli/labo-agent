"""Meta WhatsApp Business Cloud API client.

Single gateway to WhatsApp: nothing else in the app talks to Meta directly.
Outbound sends (text, reply buttons and lists, reactions) and inbound media
downloads (F2) funnel through one request helper so error semantics stay
consistent. Logs carry the wa_message_id, never the recipient's phone (ADR
0092); the outbox worker binds the conversation_id around each send.
"""

import hashlib
import hmac
from dataclasses import dataclass

import httpx
import structlog

log = structlog.get_logger(__name__)

# Meta allows documents far larger than photos; the guard keeps a file
# inside the vision request limit (32MB once base64-encoded) and out of storage.
MAX_MEDIA_BYTES = 20 * 1024 * 1024

# A tap on one of our options: read as text, stored apart so a turn knows
# the patient picked it rather than typed it (ADR 0078).
TAP_TYPE = "tap"

# Interactive message limits (Cloud API docs).
MAX_BUTTONS = 3
MAX_BUTTON_TITLE = 20
MAX_BUTTON_BODY = 1024
MAX_LIST_ROWS = 10
MAX_LIST_BODY = 4096
# A text message's body (Cloud API docs): Meta refuses a longer one for good.
MAX_TEXT_LENGTH = 4096


@dataclass(frozen=True)
class InboundMessage:
    """One message extracted from a webhook payload."""

    wa_message_id: str
    from_phone: str
    phone_number_id: str  # identifies which of our numbers received it → tenant
    type: str  # text | tap | image | pdf | audio | document | ...
    text: str | None = None
    media_id: str | None = None
    reply_to: str | None = None  # taps: the message whose option was tapped


@dataclass(frozen=True)
class DownloadedMedia:
    """Binary content of an inbound media message, fetched from Meta."""

    content: bytes
    mime_type: str
    file_size: int | None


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
                text = raw.get("text", {}).get("body") if msg_type == "text" else None
                tapped = _tapped_reply(raw) if msg_type == "interactive" else None
                if tapped is not None:
                    msg_type, text, media = TAP_TYPE, tapped, {}
                messages.append(
                    InboundMessage(
                        wa_message_id=raw.get("id", ""),
                        from_phone=raw.get("from", ""),
                        phone_number_id=phone_number_id,
                        type=_message_type(msg_type, media),
                        text=text,
                        media_id=media.get("id") if media else None,
                        reply_to=(raw.get("context") or {}).get("id") if tapped else None,
                    )
                )
    return [m for m in messages if m.wa_message_id and m.from_phone]


def _tapped_reply(raw: dict) -> str | None:
    """A tap on a reply button or a list row, as the text it stands for.

    Our option ids are that text (`services/desk/choices`), so the tap reads
    like the patient typing it; the message type (`TAP_TYPE`) keeps that it
    was picked. The title is the fallback for an id that is empty."""
    interactive = raw.get("interactive") or {}
    reply = interactive.get("button_reply") or interactive.get("list_reply")
    if not isinstance(reply, dict):
        return None
    text = (reply.get("id") or reply.get("title") or "").strip()
    return text or None


# The stored message keeps no mime type, so documents that can be an order are
# named here: a PDF becomes `pdf`, and a photo sent as a file (patients do it
# to skip compression) is just an `image`. Other documents stay `document`.
_DOCUMENT_TYPES = {
    "application/pdf": "pdf",
    "image/jpeg": "image",
    "image/png": "image",
    "image/webp": "image",
}


def _message_type(msg_type: str, media: dict) -> str:
    if msg_type != "document":
        return msg_type
    return _DOCUMENT_TYPES.get(media.get("mime_type", ""), msg_type)


class WhatsAppError(RuntimeError):
    """Raised when the Cloud API rejects a request. Retryable errors carry
    retryable=True so the outbox worker can back off instead of dead-lettering.
    A refusal from Meta carries its error code and its own explanation
    (`meta_code`, `meta_detail`), read off the response body when present."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = False,
        meta_code: int | None = None,
        meta_detail: str | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable
        self.meta_code = meta_code
        self.meta_detail = meta_detail


def _meta_error(response: httpx.Response) -> tuple[int | None, str | None]:
    """Meta's `{"error": {"code", "message", "error_data": {"details"}}}`,
    as (code, the most specific explanation). Anything else: (None, None)."""
    try:
        error = response.json().get("error")
    except (ValueError, AttributeError):
        return None, None
    if not isinstance(error, dict):
        return None, None
    code = error.get("code")
    data = error.get("error_data") if isinstance(error.get("error_data"), dict) else {}
    detail = data.get("details") or error.get("message")
    return (code if isinstance(code, int) else None), (str(detail) if detail else None)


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
    """Outbound calls to the Cloud API. Media downloads need only the token;
    sends need the number they leave from: ``sender(phone_number_id)`` binds
    one, the number of the conversation being answered (ADR 0089)."""

    def __init__(
        self,
        access_token: str,
        phone_number_id: str = "",
        api_version: str = "v21.0",
        client: httpx.AsyncClient | None = None,
    ):
        self._access_token = access_token
        self._phone_number_id = phone_number_id
        self._api_version = api_version
        self._base_url = f"https://graph.facebook.com/{api_version}"
        self._client = client

    def sender(self, phone_number_id: str) -> "WhatsAppProvider":
        """The same token and HTTP client, sending from ``phone_number_id``."""
        return WhatsAppProvider(
            access_token=self._access_token,
            phone_number_id=phone_number_id,
            api_version=self._api_version,
            client=self._client,
        )

    async def _request(
        self,
        method: str,
        url: str,
        *,
        json_payload: dict | None = None,
        timeout: float = 15.0,
    ) -> httpx.Response:
        """One authenticated HTTP call with the shared error semantics:
        network trouble and 5xx/429 are retryable, other 4xx are not."""
        headers = {"Authorization": f"Bearer {self._access_token}"}
        client = self._client or httpx.AsyncClient(timeout=timeout)
        try:
            response = await client.request(
                method, url, json=json_payload, headers=headers, timeout=timeout
            )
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
            meta_code, meta_detail = _meta_error(response)
            raise WhatsAppError(
                f"rejected {response.status_code}: {response.text}",
                status_code=response.status_code,
                meta_code=meta_code,
                meta_detail=meta_detail,
            )
        return response

    def _messages_path(self) -> str:
        if not self._phone_number_id:
            raise WhatsAppError("no number to send from: the conversation has no WhatsApp number")
        return f"{self._phone_number_id}/messages"

    async def _post(self, path: str, payload: dict) -> dict:
        url = f"{self._base_url}/{path}"
        return (await self._request("POST", url, json_payload=payload)).json()

    async def download_media(self, media_id: str) -> DownloadedMedia:
        """Fetch an inbound media object. Meta's flow is two steps, both
        authenticated with the same Bearer token:
        1. GET /{media_id} → metadata with an expiring download URL.
        2. GET {url} → the binary content.
        The URL expires within minutes, so downloads happen at processing
        time, never later from a stored URL."""
        metadata = (await self._request("GET", f"{self._base_url}/{media_id}", timeout=15.0)).json()
        url = metadata.get("url")
        if not url:
            raise WhatsAppError(f"media {media_id}: metadata response without url")
        mime_type = metadata.get("mime_type", "application/octet-stream")
        file_size = metadata.get("file_size")
        if file_size is not None and int(file_size) > MAX_MEDIA_BYTES:
            raise WhatsAppError(
                f"media {media_id}: declared size {file_size} exceeds cap",
                status_code=413,
            )

        content = (await self._request("GET", url, timeout=30.0)).content
        if len(content) > MAX_MEDIA_BYTES:
            raise WhatsAppError(
                f"media {media_id}: downloaded {len(content)} bytes exceeds cap",
                status_code=413,
            )
        log.info("whatsapp.media_downloaded", media_id=media_id, bytes=len(content))
        return DownloadedMedia(content=content, mime_type=mime_type, file_size=file_size)

    async def send_text(self, to: str, body: str) -> str:
        """Send a plain text message. `to` is the WhatsApp id as received;
        it is normalized for Meta. Returns the WhatsApp message id."""
        recipient = to_sendable_phone(to)
        data = await self._post(
            self._messages_path(),
            {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": recipient,
                "type": "text",
                "text": {"preview_url": False, "body": body},
            },
        )
        wa_message_id = data.get("messages", [{}])[0].get("id", "")
        log.info("whatsapp.sent", wa_message_id=wa_message_id)
        return wa_message_id

    async def send_options(
        self, to: str, body: str, options: list[dict], button: str = "Ver opciones"
    ) -> str:
        """Send `body` with options to tap: reply buttons when there are up
        to three short ones, a list otherwise. Each option is `{reply, title,
        description}`; `reply` is the id, which comes back on the tap.
        Returns the WhatsApp message id."""
        recipient = to_sendable_phone(to)
        as_buttons = (
            len(options) <= MAX_BUTTONS
            and all(len(o["title"]) <= MAX_BUTTON_TITLE for o in options)
            and len(body) <= MAX_BUTTON_BODY
        )
        if as_buttons:
            interactive = {
                "type": "button",
                "body": {"text": body},
                "action": {
                    "buttons": [
                        {"type": "reply", "reply": {"id": o["reply"], "title": o["title"]}}
                        for o in options
                    ]
                },
            }
        else:
            if len(options) > MAX_LIST_ROWS or len(body) > MAX_LIST_BODY:
                raise WhatsAppError(f"{len(options)} options or a {len(body)}-char body")
            rows = []
            for o in options:
                row = {"id": o["reply"], "title": o["title"]}
                if o.get("description"):
                    row["description"] = o["description"]
                rows.append(row)
            interactive = {
                "type": "list",
                "body": {"text": body},
                "action": {"button": button, "sections": [{"rows": rows}]},
            }
        data = await self._post(
            self._messages_path(),
            {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": recipient,
                "type": "interactive",
                "interactive": interactive,
            },
        )
        wa_message_id = data.get("messages", [{}])[0].get("id", "")
        log.info(
            "whatsapp.sent_options",
            wa_message_id=wa_message_id,
            kind=interactive["type"],
            options=len(options),
        )
        return wa_message_id

    async def react(self, to: str, wa_message_id: str, emoji: str = "👍") -> None:
        """Put an emoji on an inbound user message. No chat bubble.

        Cloud API reaction messages target a received ``wamid``. Used by
        ``/reset`` (ADR 0046) so the wipe can ack without leaving assistant
        history. Does not persist a ``messages`` row.
        """
        recipient = to_sendable_phone(to)
        await self._post(
            self._messages_path(),
            {
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": recipient,
                "type": "reaction",
                "reaction": {"message_id": wa_message_id, "emoji": emoji},
            },
        )
        log.info("whatsapp.reacted", wa_message_id=wa_message_id, emoji=emoji)

    async def mark_read(self, wa_message_id: str) -> None:
        await self._post(
            self._messages_path(),
            {"messaging_product": "whatsapp", "status": "read", "message_id": wa_message_id},
        )
