"""Local stand-ins for Meta and the bucket: the demo without credentials.

Used only when ``DEMO_CHAT`` is on and ``ENVIRONMENT`` is ``local``
(``Settings.demo_enabled``). The desk engine, its tools, the outbox and the
operator panel are the real ones: only the two external ends change. What the
agent sends is already in ``messages``; this keeps the tappable options, which
the log stores as text.
"""

import asyncio
import uuid
from pathlib import Path
from urllib.parse import quote

import structlog

from app.providers.storage import StorageError
from app.providers.whatsapp import DownloadedMedia, WhatsAppError, WhatsAppProvider

log = structlog.get_logger(__name__)

FILES_PATH = "/demo/files"


class LocalWhatsApp(WhatsAppProvider):
    """Same interface as the Cloud API client; nothing leaves the machine."""

    def __init__(self) -> None:
        super().__init__(access_token="")
        self.options: dict[str, list[dict]] = {}
        self._media: dict[str, DownloadedMedia] = {}

    def sender(self, phone_number_id: str) -> "LocalWhatsApp":
        return self

    def add_media(self, content: bytes, mime_type: str) -> str:
        media_id = f"demo-{uuid.uuid4()}"
        self._media[media_id] = DownloadedMedia(content, mime_type, len(content))
        return media_id

    async def download_media(self, media_id: str) -> DownloadedMedia:
        media = self._media.get(media_id)
        if media is None:  # the process restarted: ask for the photo again
            raise WhatsAppError(f"media {media_id}: not in this process", status_code=404)
        return media

    async def send_text(self, to: str, body: str) -> str:
        return f"demo.out.{uuid.uuid4()}"

    async def send_options(
        self, to: str, body: str, options: list[dict], button: str = "Ver opciones"
    ) -> str:
        wa_message_id = await self.send_text(to, body)
        self.options[wa_message_id] = options
        return wa_message_id

    async def react(self, to: str, wa_message_id: str, emoji: str = "👍") -> None:
        log.info("demo.reacted", wa_message_id=wa_message_id)

    async def mark_read(self, wa_message_id: str) -> None:
        return None


class LocalStorage:
    """``MediaStorage`` on a folder; links are served by the demo router."""

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    def path(self, key: str) -> Path:
        path = (self._root / key).resolve()
        if not path.is_relative_to(self._root):
            raise StorageError(f"key outside the storage folder: {key}")
        return path

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        path = self.path(key)

        def write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

        try:
            await asyncio.to_thread(write)
        except OSError as exc:
            raise StorageError(f"put {key} failed: {exc}") from exc

    async def exists(self, key: str) -> bool:
        return self.path(key).is_file()

    async def presigned_url(
        self, key: str, *, expires_in: int = 300, filename: str | None = None
    ) -> str:
        url = f"{FILES_PATH}/{quote(key)}"
        return f"{url}?filename={quote(filename)}" if filename else url
