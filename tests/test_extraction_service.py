"""ExtractionService tests (F3.1): the service is phase A of the durable
pipeline — download → bucket → vision — and persists nothing. Every provider
failure becomes ExtractionError; WhatsApp, storage and the LLM are faked.

Persistence moved to the outbox outcome transaction (`InboundService
.process_order_extraction` + `OrderRepository.create_or_reuse`), so those
guarantees are tested in `test_order_flow.py`, not here.
"""

import io

import pytest
from PIL import Image

from app.domain.order import OrderExtraction
from app.providers.llm import LLMError
from app.providers.storage import StorageError
from app.providers.whatsapp import DownloadedMedia, WhatsAppError
from app.services.extraction import MAX_IMAGE_DIMENSION, ExtractionError, ExtractionService

JPEG_BYTES = b"\xff\xd8\xff\xe0photo"


def big_png() -> bytes:
    """A 3000x2000 photo — the kind that makes vision slow without downscaling."""
    img = Image.new("RGB", (3000, 2000), "white")
    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    return buffer.getvalue()


class FakeWhatsApp:
    def __init__(self, error: Exception | None = None, media: DownloadedMedia | None = None):
        self.error = error
        self.media = media or DownloadedMedia(
            content=JPEG_BYTES, mime_type="image/jpeg", file_size=len(JPEG_BYTES)
        )
        self.calls: list[str] = []

    async def download_media(self, media_id: str) -> DownloadedMedia:
        self.calls.append(media_id)
        if self.error is not None:
            raise self.error
        return self.media


class FakeStorage:
    def __init__(self, error: Exception | None = None):
        self.error = error
        self.puts: list[tuple[str, bytes, str]] = []

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        self.puts.append((key, data, content_type))
        if self.error is not None:
            raise self.error


class FakeVisionLLM:
    def __init__(self, extraction: OrderExtraction | None = None, error: Exception | None = None):
        self.extraction = extraction or OrderExtraction(
            is_medical_order=True,
            patient_full_name="PÉREZ, JUAN",
            insurer_name="OSDE 210",
            practices=[{"name": "Glucemia", "abbreviation": "GLU"}],
        )
        self.error = error
        self.calls: list[dict] = []

    async def extract_order(self, image: bytes, media_type: str, **kwargs) -> OrderExtraction:
        self.calls.append({"image": image, "media_type": media_type, **kwargs})
        if self.error is not None:
            raise self.error
        return self.extraction


def make_service(whatsapp, storage, llm) -> ExtractionService:
    return ExtractionService(whatsapp=whatsapp, storage=storage, llm=llm)


async def test_happy_path_downloads_stores_and_extracts():
    whatsapp, storage, llm = FakeWhatsApp(), FakeStorage(), FakeVisionLLM()
    service = make_service(whatsapp, storage, llm)

    extraction = await service.extract_photo(
        tenant_slug="galizia",
        conversation_id="00000000-0000-0000-0000-000000000001",
        wa_message_id="wamid.photo1",
        media_id="media-1",
    )

    assert extraction == llm.extraction
    # Download → deterministic bucket key → vision, in that order.
    assert whatsapp.calls == ["media-1"]
    assert storage.puts == [("galizia/wamid.photo1.jpg", JPEG_BYTES, "image/jpeg")]
    assert llm.calls[0]["image"] == JPEG_BYTES
    assert llm.calls[0]["media_type"] == "image/jpeg"
    assert llm.calls[0]["conversation_id"] == "00000000-0000-0000-0000-000000000001"
    assert llm.calls[0]["tenant_id"] == "galizia"


@pytest.mark.parametrize(
    "failing,error",
    [
        ("whatsapp", WhatsAppError("meta down", retryable=True)),
        ("storage", StorageError("bucket down", retryable=True)),
        ("llm", LLMError("vision down", retryable=True)),
    ],
    ids=["download_fails", "upload_fails", "vision_fails"],
)
async def test_any_provider_failure_raises_extraction_error(failing, error):
    fakes = {"whatsapp": FakeWhatsApp(), "storage": FakeStorage(), "llm": FakeVisionLLM()}
    fakes[failing].error = error
    service = make_service(fakes["whatsapp"], fakes["storage"], fakes["llm"])

    with pytest.raises(ExtractionError):
        await service.extract_photo(
            tenant_slug="galizia",
            conversation_id="00000000-0000-0000-0000-000000000001",
            wa_message_id="wamid.photo2",
            media_id="media-2",
        )


async def test_bucket_keeps_original_vision_sees_downscaled():
    """The photo stored is the original as downloaded from Meta; what reaches
    the vision model is normalized (≤1600px JPEG) — the F2.4 latency fix."""
    photo = big_png()
    whatsapp = FakeWhatsApp(media=DownloadedMedia(content=photo, mime_type="image/png",
                                                  file_size=len(photo)))
    storage, llm = FakeStorage(), FakeVisionLLM()
    service = make_service(whatsapp, storage, llm)

    await service.extract_photo(
        tenant_slug="galizia",
        conversation_id="00000000-0000-0000-0000-000000000001",
        wa_message_id="wamid.photo3",
        media_id="media-3",
    )

    # Bucket: the original PNG, byte for byte.
    assert storage.puts == [("galizia/wamid.photo3.png", photo, "image/png")]
    # Vision: a downscaled JPEG.
    assert llm.calls[0]["media_type"] == "image/jpeg"
    vision_bytes = llm.calls[0]["image"]
    with Image.open(io.BytesIO(vision_bytes)) as img:
        assert max(img.width, img.height) <= MAX_IMAGE_DIMENSION


async def test_small_image_reaches_vision_untouched():
    whatsapp = FakeWhatsApp()
    storage, llm = FakeStorage(), FakeVisionLLM()
    service = make_service(whatsapp, storage, llm)

    await service.extract_photo(
        tenant_slug="galizia",
        conversation_id="00000000-0000-0000-0000-000000000001",
        wa_message_id="wamid.photo4",
        media_id="media-4",
    )

    assert storage.puts == [("galizia/wamid.photo4.jpg", JPEG_BYTES, "image/jpeg")]
    assert llm.calls[0]["image"] == JPEG_BYTES
    assert llm.calls[0]["media_type"] == "image/jpeg"
