"""ExtractionService tests against the real database: the pipeline turns one
inbound image into one `orders` row with the raw extraction, and every
provider failure becomes ExtractionError without persisting anything.
WhatsApp, storage and the LLM are faked; persistence is real."""

import io
import uuid

import pytest
from PIL import Image
from sqlalchemy import select

from app.domain.order import OrderExtraction, OrderStatus
from app.domain.tenant import Tenant as TenantConfig
from app.models import Order
from app.providers.llm import LLMError
from app.providers.storage import StorageError
from app.providers.whatsapp import DownloadedMedia, WhatsAppError
from app.repositories.conversations import ConversationRepository
from app.repositories.tenants import TenantRepository
from app.services.extraction import ExtractionError, ExtractionService, MAX_IMAGE_DIMENSION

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


@pytest.fixture
async def seeded_conversation(db_sessionmaker):
    config = TenantConfig(id=f"lab-{uuid.uuid4().hex[:8]}", name="Lab", wa_phone_number_id=None)
    async with db_sessionmaker() as session, session.begin():
        tenant = await TenantRepository(session).sync_from_config(config)
        conversation = await ConversationRepository(session).get_or_create(
            tenant.id, f"54911{uuid.uuid4().int % 10**8:08d}"
        )
        tenant_slug = tenant.slug
        conversation_id = conversation.id
    return tenant_slug, conversation_id


async def stored_orders(db_sessionmaker, conversation_id) -> list[Order]:
    async with db_sessionmaker() as session:
        return list(
            (
                await session.execute(
                    select(Order).where(Order.conversation_id == conversation_id)
                )
            ).scalars()
        )


async def test_happy_path_persists_raw_extraction(db_sessionmaker, seeded_conversation):
    tenant_slug, conversation_id = seeded_conversation
    whatsapp, storage, llm = FakeWhatsApp(), FakeStorage(), FakeVisionLLM()
    service = ExtractionService(db_sessionmaker, whatsapp=whatsapp, storage=storage, llm=llm)

    result = await service.process_image(
        tenant_slug=tenant_slug,
        conversation_id=conversation_id,
        wa_message_id="wamid.photo1",
        media_id="media-1",
    )

    assert result.extraction == llm.extraction
    orders = await stored_orders(db_sessionmaker, conversation_id)
    assert [o.id for o in orders] == [result.order_id]
    order = orders[0]
    assert order.status == OrderStatus.EXTRACTED.value
    # Raw output, exactly what the model returned — no normalization here.
    assert order.extraction == llm.extraction.model_dump()
    # Download → deterministic bucket key → vision, in that order.
    assert whatsapp.calls == ["media-1"]
    assert storage.puts == [(f"{tenant_slug}/wamid.photo1.jpg", JPEG_BYTES, "image/jpeg")]
    assert llm.calls[0]["image"] == JPEG_BYTES
    assert llm.calls[0]["media_type"] == "image/jpeg"
    assert llm.calls[0]["conversation_id"] == str(conversation_id)
    assert llm.calls[0]["tenant_id"] == tenant_slug


@pytest.mark.parametrize(
    "failing,error",
    [
        ("whatsapp", WhatsAppError("meta down", retryable=True)),
        ("storage", StorageError("bucket down", retryable=True)),
        ("llm", LLMError("vision down", retryable=True)),
    ],
    ids=["download_fails", "upload_fails", "vision_fails"],
)
async def test_any_provider_failure_raises_and_persists_nothing(
    db_sessionmaker, seeded_conversation, failing, error
):
    tenant_slug, conversation_id = seeded_conversation
    fakes = {"whatsapp": FakeWhatsApp(), "storage": FakeStorage(), "llm": FakeVisionLLM()}
    fakes[failing].error = error
    service = ExtractionService(
        db_sessionmaker,
        whatsapp=fakes["whatsapp"],
        storage=fakes["storage"],
        llm=fakes["llm"],
    )

    with pytest.raises(ExtractionError):
        await service.process_image(
            tenant_slug=tenant_slug,
            conversation_id=conversation_id,
            wa_message_id="wamid.photo2",
            media_id="media-2",
        )

    assert await stored_orders(db_sessionmaker, conversation_id) == []


async def test_bucket_keeps_original_vision_sees_downscaled(db_sessionmaker, seeded_conversation):
    """The photo stored is the original as downloaded from Meta; what reaches
    the vision model is normalized (≤1600px JPEG) — the F2.4 latency fix."""
    tenant_slug, conversation_id = seeded_conversation
    photo = big_png()
    whatsapp = FakeWhatsApp(media=DownloadedMedia(content=photo, mime_type="image/png",
                                                  file_size=len(photo)))
    storage, llm = FakeStorage(), FakeVisionLLM()
    service = ExtractionService(db_sessionmaker, whatsapp=whatsapp, storage=storage, llm=llm)

    await service.process_image(
        tenant_slug=tenant_slug,
        conversation_id=conversation_id,
        wa_message_id="wamid.photo3",
        media_id="media-3",
    )

    # Bucket: the original PNG, byte for byte.
    assert storage.puts == [(f"{tenant_slug}/wamid.photo3.png", photo, "image/png")]
    # Vision: a downscaled JPEG.
    assert llm.calls[0]["media_type"] == "image/jpeg"
    vision_bytes = llm.calls[0]["image"]
    with Image.open(io.BytesIO(vision_bytes)) as img:
        assert max(img.width, img.height) <= MAX_IMAGE_DIMENSION


async def test_small_image_reaches_vision_untouched(db_sessionmaker, seeded_conversation):
    tenant_slug, conversation_id = seeded_conversation
    whatsapp = FakeWhatsApp()
    storage, llm = FakeStorage(), FakeVisionLLM()
    service = ExtractionService(db_sessionmaker, whatsapp=whatsapp, storage=storage, llm=llm)

    await service.process_image(
        tenant_slug=tenant_slug,
        conversation_id=conversation_id,
        wa_message_id="wamid.photo4",
        media_id="media-4",
    )

    assert storage.puts == [(f"{tenant_slug}/wamid.photo4.jpg", JPEG_BYTES, "image/jpeg")]
    assert llm.calls[0]["image"] == JPEG_BYTES
    assert llm.calls[0]["media_type"] == "image/jpeg"
