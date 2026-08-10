"""Order-photo extraction pipeline (F2): download → bucket → vision → persist.

One inbound image becomes one `orders` row whose `extraction` JSONB holds the
raw vision output (per docs/database.md: raw extraction vs validated data —
nothing here interprets or validates).

The pipeline is invoked by the inbound service *after* the fixed ack is safely
enqueued, and its result drives the second patient reply (coverage report,
candidate disambiguation, retake request or human handoff). Failures raise
`ExtractionError` and the caller derives to a human — no patient is left
without an answer, and the photo remains re-processable from its Meta media id.

The bucket key is derived from the message (`media_key`), never stored:
`messages` is append-only, and re-running the pipeline overwrites the same
object (idempotent by construction).
"""

import uuid
from dataclasses import dataclass

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.order import OrderExtraction, OrderStatus
from app.models import Order
from app.providers.llm import LLMError
from app.providers.storage import MediaStorage, StorageError, media_key
from app.providers.whatsapp import WhatsAppError

log = structlog.get_logger(__name__)


class ExtractionError(RuntimeError):
    """Any step of the pipeline failed (download, upload or vision). The
    original error is chained; the caller turns it into a human handoff."""


@dataclass(frozen=True)
class ExtractionResult:
    """What the pipeline produced: the persisted order id and the raw
    extraction itself (the caller needs it for coverage matching)."""

    order_id: uuid.UUID
    extraction: OrderExtraction


class ExtractionService:
    """Orchestrates the providers that turn an order photo into a stored,
    raw extraction. Holds no conversation state and never touches the FSM."""

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        whatsapp,
        storage: MediaStorage,
        llm,
    ):
        self._sessionmaker = sessionmaker
        self._whatsapp = whatsapp
        self._storage = storage
        self._llm = llm

    async def process_image(
        self,
        *,
        tenant_slug: str,
        conversation_id: uuid.UUID,
        wa_message_id: str,
        media_id: str,
    ) -> ExtractionResult:
        """Run the full pipeline for one inbound image; returns the persisted
        order id plus the raw extraction. Raises ExtractionError on any failure."""
        logger = log.bind(
            conversation_id=str(conversation_id), wa_message_id=wa_message_id
        )
        try:
            media = await self._whatsapp.download_media(media_id)
            key = media_key(tenant_slug, wa_message_id, media.mime_type)
            await self._storage.put(key, media.content, media.mime_type)
            extraction = await self._llm.extract_order(
                media.content,
                media.mime_type,
                conversation_id=str(conversation_id),
                tenant_id=tenant_slug,
            )
        except (WhatsAppError, StorageError, LLMError) as exc:
            raise ExtractionError(str(exc)) from exc

        async with self._sessionmaker() as session, session.begin():
            order = Order(
                conversation_id=conversation_id,
                extraction=extraction.model_dump(),
                status=OrderStatus.EXTRACTED.value,
            )
            session.add(order)
            await session.flush()
            order_id = order.id

        logger.info(
            "extraction.done",
            order_id=str(order_id),
            key=key,
            is_medical_order=extraction.is_medical_order,
            practices=len(extraction.practices),
            illegible=extraction.illegible_fields,
        )
        return ExtractionResult(order_id=order_id, extraction=extraction)
