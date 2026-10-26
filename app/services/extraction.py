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

Failures raise `ExtractionError`. A `rejected` one is about this photo (Meta
will not hand it over, it is too large, or vision refuses it): the caller
stores it as unreadable and the patient is asked for another. An `account`
one is ours (Anthropic refuses our account): the caller hands off at once and
alerts the developers. Anything else is retried by the outbox and, once spent, derives to a human — no patient is
left without an answer, and the photo remains re-processable from its Meta
media id.
"""

import asyncio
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
# Decompression-bomb cap. A 20 MB PNG can declare gigapixels, and decoding
# takes ~3 bytes per pixel, times `OUTBOX_CONCURRENCY` photos at once. Photos
# sent as photos arrive already downscaled by WhatsApp; a full-resolution
# phone shot sent as a document is at most ~64 MP, so 70 MP admits it (~210 MB
# decoded). Pillow raises above twice this on open; above it, so does
# `preprocess_image`. Tunable if a real order is ever refused.
MAX_IMAGE_PIXELS = 70_000_000
Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS
# Meta answers these when the token is wrong, not when the photo is: retrying
# (and then a person) is the right path, not asking the patient for another.
_AUTH_STATUSES = frozenset({401, 403})


class ExtractionError(RuntimeError):
    """Any step of the pipeline failed (download, upload or vision). The
    original error is chained. ``rejected``: retrying this photo cannot
    succeed, so the patient is asked for another instead of a handoff.
    ``account``: vision refused our Anthropic account (``LLMError.account``);
    no photo and no retry can succeed until someone fixes it."""

    def __init__(self, message: str, *, rejected: bool = False, account: bool = False):
        super().__init__(message)
        self.rejected = rejected
        self.account = account


class ImageTooLarge(ValueError):
    """The image declares more than `MAX_IMAGE_PIXELS` (a decompression bomb
    or an absurd resolution); it is never decoded."""


def preprocess_image(data: bytes, media_type: str) -> tuple[bytes, str]:
    """Normalize a photo for vision: downscale very large images and re-encode
    to JPEG. Small images are returned untouched (no quality loss from a
    re-encode). Corrupt or exotic inputs fall through unchanged — the vision
    model reports them as not-an-order rather than the pipeline failing. An
    image over `MAX_IMAGE_PIXELS` raises `ImageTooLarge` before decoding.

    CPU-bound: async callers run it in a thread (`asyncio.to_thread`).

    The *stored* photo is always the original; only what vision sees is
    normalized. A PDF goes to vision as sent: the API renders its pages."""
    if media_type == PDF_MEDIA_TYPE:
        return data, media_type
    try:
        with Image.open(io.BytesIO(data)) as img:
            # `open` reads only the header: nothing is decoded yet.
            if img.width * img.height > MAX_IMAGE_PIXELS:
                raise ImageTooLarge(f"image is {img.width}x{img.height} pixels")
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
    except ImageTooLarge:
        raise
    except Image.DecompressionBombError as exc:
        raise ImageTooLarge(str(exc)) from exc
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
            # Off the event loop: decoding a 12 MP photo takes up to a second.
            vision_bytes, vision_type = await asyncio.to_thread(
                preprocess_image, media.content, media.mime_type
            )
            extraction = await self._llm.extract_order(
                vision_bytes,
                vision_type,
                conversation_id=str(conversation_id),
                tenant_id=tenant_slug,
            )
        except ImageTooLarge as exc:
            raise ExtractionError(str(exc), rejected=True) from exc
        except (WhatsAppError, StorageError, LLMError) as exc:
            raise ExtractionError(
                str(exc),
                rejected=_rejects_photo(exc),
                account=isinstance(exc, LLMError) and exc.account,
            ) from exc

        logger.info(
            "extraction.done",
            key=key,
            is_medical_order=extraction.is_medical_order,
            practices=len(extraction.practices),
            illegible=extraction.illegible_fields,
        )
        return extraction


def _rejects_photo(exc: Exception) -> bool:
    """A failure that retrying the same photo cannot fix: vision refuses it
    (a 4xx), or Meta will not hand it over (expired media, over the size
    cap) — except an auth or account error, which is ours, not the photo's."""
    if isinstance(exc, LLMError):
        return not exc.retryable and not exc.account
    if isinstance(exc, WhatsAppError):
        return not exc.retryable and exc.status_code not in _AUTH_STATUSES
    return False
