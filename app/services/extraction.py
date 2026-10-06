"""Order extraction pipeline (F2): download → bucket → vision, for a photo
or a PDF of the order.

Since F3.1 this is phase A of a durable pipeline: it returns the *raw* vision
output (per docs/database.md: raw extraction vs validated data — nothing here
interprets or validates) and persists nothing. Persistence happens later, in
the outbox worker's outcome transaction, where the order row and the reply are
committed atomically and keyed by `wa_message_id` (idempotent against retries —
see `app/repositories/orders.py`).

The bucket key is derived from the message (`media_key`), never stored:
`messages` is append-only, and re-running the pipeline overwrites the same
object (idempotent by construction).

Failures raise `ExtractionError`; the caller (inbound outcome) derives to a
human — no patient is left without an answer, and the photo remains
re-processable from its Meta media id.
"""

import io
import uuid

import structlog
from PIL import Image

from app.domain.order import OrderExtraction
from app.providers.llm import PDF_MEDIA_TYPE, LLMError
from app.providers.storage import MediaStorage, StorageError, media_key
from app.providers.whatsapp import WhatsAppError

log = structlog.get_logger(__name__)

# Vision reads a normalized image: phone photos are 12MP and make Sonnet slow
# and expensive (image tokens scale with pixel count). 1600px on the long side
# is plenty for a legible order and keeps inference fast.
MAX_IMAGE_DIMENSION = 1600
VISION_JPEG_QUALITY = 85


class ExtractionError(RuntimeError):
    """Any step of the pipeline failed (download, upload or vision). The
    original error is chained; the caller turns it into a human handoff."""


def preprocess_image(data: bytes, media_type: str) -> tuple[bytes, str]:
    """Normalize a photo for vision: downscale very large images and re-encode
    to JPEG. Small images are returned untouched (no quality loss from a
    re-encode). Corrupt or exotic inputs fall through unchanged — the vision
    model reports them as not-an-order rather than the pipeline failing.

    The *stored* photo is always the original; only what vision sees is
    normalized. A PDF goes to vision as sent: the API renders its pages."""
    if media_type == PDF_MEDIA_TYPE:
        return data, media_type
    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.width <= MAX_IMAGE_DIMENSION and img.height <= MAX_IMAGE_DIMENSION:
                return data, media_type
            if img.mode in ("RGBA", "LA"):
                # Transparency over a white background, or JPEG would render black.
                background = Image.new("RGB", img.size, "white")
                background.paste(img, mask=img.split()[-1])
                img = background
            else:
                img = img.convert("RGB")
            img.thumbnail((MAX_IMAGE_DIMENSION, MAX_IMAGE_DIMENSION))
            buffer = io.BytesIO()
            img.save(buffer, format="JPEG", quality=VISION_JPEG_QUALITY)
            return buffer.getvalue(), "image/jpeg"
    except Exception:  # noqa: BLE001 — never fail the pipeline on an unreadable image
        return data, media_type


class ExtractionService:
    """Orchestrates the providers that turn an order photo into a raw
    extraction. Holds no conversation state, never touches the FSM and — since
    F3.1 — persists nothing: the caller decides what to do with the result.
    """

    def __init__(
        self,
        whatsapp,
        storage: MediaStorage,
        llm,
    ):
        self._whatsapp = whatsapp
        self._storage = storage
        self._llm = llm

    async def extract_photo(
        self,
        *,
        tenant_slug: str,
        conversation_id: uuid.UUID,
        wa_message_id: str,
        media_id: str,
    ) -> OrderExtraction:
        """Phase A of the durable pipeline: download → bucket → vision, in that
        order. Returns the raw extraction; raises ExtractionError on any
        failure."""
        logger = log.bind(conversation_id=str(conversation_id), wa_message_id=wa_message_id)
        try:
            media = await self._whatsapp.download_media(media_id)
            key = media_key(tenant_slug, wa_message_id, media.mime_type)
            await self._storage.put(key, media.content, media.mime_type)
            # Vision sees the normalized photo; the bucket keeps the original.
            vision_bytes, vision_type = preprocess_image(media.content, media.mime_type)
            extraction = await self._llm.extract_order(
                vision_bytes,
                vision_type,
                conversation_id=str(conversation_id),
                tenant_id=tenant_slug,
            )
        except (WhatsAppError, StorageError, LLMError) as exc:
            raise ExtractionError(str(exc)) from exc

        logger.info(
            "extraction.done",
            key=key,
            is_medical_order=extraction.is_medical_order,
            practices=len(extraction.practices),
            illegible=extraction.illegible_fields,
        )
        return extraction
