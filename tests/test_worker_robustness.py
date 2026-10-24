"""Worker robustness (audit 2026-10-21): a stale turn does not spend an
attempt, a photo that cannot be fetched or decoded asks for another, a
truncated model step is never sent, and LabWin's odd 200s are LabWinError."""

import io
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import anthropic
import httpx
import pytest
from PIL import Image

from app.config import Settings
from app.domain.conversation import ConversationState
from app.domain.form import IntakeForm
from app.domain.tenant import Sede
from app.domain.tenant import Tenant as TenantConfig
from app.models import Conversation, OutboxItem
from app.providers.labwin import LabWinError, LabWinProvider
from app.providers.llm import LLMError, LLMProvider
from app.providers.whatsapp import WhatsAppError
from app.repositories.outbox import (
    OUTBOX_TYPE_CONVERSATION_TURN,
    STATUS_DONE,
    STATUS_PENDING,
    STATUS_PROCESSING,
)
from app.services.desk import templates
from app.services.desk.engine import DeskEngine, StaleTurn, _Snapshot
from app.services.extraction import (
    MAX_IMAGE_PIXELS,
    ExtractionError,
    ExtractionService,
    ImageTooLarge,
    preprocess_image,
)
from app.workers.outbox import OutboxWorker

# -- StaleTurn: requeued, never counted ------------------------------------------


class StaleDesk:
    async def process_turn(self, payload, *, attempts, max_attempts):
        raise StaleTurn("version 3 != 2")


class FailingDesk:
    async def process_turn(self, payload, *, attempts, max_attempts):
        raise RuntimeError("boom")


@pytest.fixture
async def conversation(sessionmaker, tenant) -> Conversation:
    async with sessionmaker() as session, session.begin():
        row = Conversation(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            wa_phone="5490000000002",
            state=ConversationState.INICIO.value,
        )
        session.add(row)
    return row


async def _turn(sessionmaker, conversation, *, status: str, attempts: int = 0) -> int:
    async with sessionmaker() as session, session.begin():
        item = OutboxItem(
            type=OUTBOX_TYPE_CONVERSATION_TURN,
            conversation_id=conversation.id,
            payload={"conversation_id": str(conversation.id), "tenant_slug": "labdemo"},
            status=status,
            attempts=attempts,
        )
        session.add(item)
        await session.flush()
        return item.id


async def _run(sessionmaker, desk, item_id: int, attempts: int, conversation) -> None:
    worker = OutboxWorker(sessionmaker, Settings(_env_file=None), whatsapp=None, desk=desk)
    payload = {"conversation_id": str(conversation.id), "tenant_slug": "labdemo"}
    await worker._run(item_id, OUTBOX_TYPE_CONVERSATION_TURN, payload, attempts)


async def _item(sessionmaker, item_id: int) -> OutboxItem:
    async with sessionmaker() as session:
        return await session.get(OutboxItem, item_id)


async def test_stale_turn_goes_back_to_pending_without_an_attempt(sessionmaker, conversation):
    item_id = await _turn(sessionmaker, conversation, status=STATUS_PROCESSING, attempts=2)
    before = datetime.now(UTC)
    await _run(sessionmaker, StaleDesk(), item_id, 2, conversation)
    item = await _item(sessionmaker, item_id)
    assert item.status == STATUS_PENDING
    assert item.attempts == 2
    assert item.locked_until is None
    assert item.next_retry_at <= datetime.now(UTC)
    assert item.next_retry_at >= before.replace(microsecond=0)


async def test_stale_turn_folds_into_a_newer_pending_turn(sessionmaker, conversation):
    """The patient wrote while the turn ran: a pending turn already exists,
    and the partial unique index allows only one."""
    running = await _turn(sessionmaker, conversation, status=STATUS_PROCESSING, attempts=3)
    newer = await _turn(sessionmaker, conversation, status=STATUS_PENDING)
    await _run(sessionmaker, StaleDesk(), running, 3, conversation)
    assert (await _item(sessionmaker, running)).status == STATUS_DONE
    pending = await _item(sessionmaker, newer)
    assert pending.status == STATUS_PENDING
    assert pending.attempts == 3


async def test_a_real_failure_still_counts(sessionmaker, conversation):
    item_id = await _turn(sessionmaker, conversation, status=STATUS_PROCESSING)
    await _run(sessionmaker, FailingDesk(), item_id, 0, conversation)
    item = await _item(sessionmaker, item_id)
    assert (item.status, item.attempts) == (STATUS_PENDING, 1)


# -- Photos: what cannot succeed on a retry asks for another ----------------------


@pytest.mark.parametrize(
    "size",
    [
        (10_000, 8_000),  # over the cap: our own check
        (15_000, 10_000),  # over twice the cap: Pillow's DecompressionBombError
    ],
)
def test_preprocess_refuses_an_image_over_the_pixel_cap(size):
    buffer = io.BytesIO()
    # 1-bit: a few MB in memory, a few KB as PNG.
    Image.new("1", size).save(buffer, format="PNG")
    assert size[0] * size[1] > MAX_IMAGE_PIXELS
    with pytest.raises(ImageTooLarge):
        preprocess_image(buffer.getvalue(), "image/png")


class FakeDownload:
    def __init__(self, error: Exception):
        self._error = error

    async def download_media(self, media_id):
        raise self._error


async def _extract(error: Exception) -> ExtractionError:
    service = ExtractionService(whatsapp=FakeDownload(error), storage=None, llm=None)
    with pytest.raises(ExtractionError) as caught:
        await service.extract_photo(
            tenant_slug="labdemo",
            conversation_id=uuid.uuid4(),
            wa_message_id="wamid.1",
            media_id="media-1",
        )
    return caught.value


@pytest.mark.parametrize(
    ("error", "rejected"),
    [
        (WhatsAppError("too large", status_code=413), True),
        (WhatsAppError("gone", status_code=404), True),
        (WhatsAppError("bad token", status_code=401), False),
        (WhatsAppError("upstream 502", status_code=502, retryable=True), False),
        (LLMError("400 bad image"), True),
        (LLMError("overloaded", retryable=True), False),
        (LLMError("credit balance is too low", account=True), False),
    ],
)
async def test_which_failures_reject_the_photo(error, rejected):
    assert (await _extract(error)).rejected is rejected


async def test_an_account_failure_is_flagged_on_the_extraction_error():
    caught = await _extract(LLMError("credit balance is too low", account=True))
    assert caught.account is True
    assert (await _extract(LLMError("400 bad image"))).account is False


# -- Anthropic refusing our account is ours, never the photo's --------------------


def _status_error(status: int, message: str) -> anthropic.APIStatusError:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx.Response(status, request=request)
    error_class = {
        400: anthropic.BadRequestError,
        401: anthropic.AuthenticationError,
        403: anthropic.PermissionDeniedError,
        404: anthropic.NotFoundError,
        529: anthropic.OverloadedError,
    }[status]
    return error_class(message, response=response, body=None)


class RaisingMessages:
    def __init__(self, error: Exception):
        self._error = error

    async def create(self, **kwargs):
        raise self._error


@pytest.mark.parametrize(
    ("status", "message", "account", "retryable"),
    [
        (
            400,
            "Your credit balance is too low to access the Anthropic API. "
            "Please go to Plans & Billing to upgrade or purchase credits.",
            True,
            False,
        ),
        (401, "invalid x-api-key", True, False),
        (403, "permission denied", True, False),
        (404, "model: claude-nonexistent", True, False),
        (400, "Could not process image", False, False),
        (529, "Overloaded", False, True),
    ],
)
async def test_which_model_failures_are_our_account(status, message, account, retryable):
    client = SimpleNamespace(messages=RaisingMessages(_status_error(status, message)))
    llm = LLMProvider(api_key="test", client=client)
    with pytest.raises(LLMError) as caught:
        await llm._create_message(None, model="claude-sonnet-5", max_tokens=1, messages=[])
    assert (caught.value.account, caught.value.retryable) == (account, retryable)


class AccountRefusedLLM:
    async def desk_turn(self, **kwargs):
        raise LLMError("API error 400: credit balance is too low", account=True)


# -- A step cut off by max_tokens is never sent ------------------------------------


class TruncatingLLM:
    async def desk_turn(self, **kwargs):
        return SimpleNamespace(
            stop_reason="max_tokens",
            content=[SimpleNamespace(type="text", text="Para seguir necesito tu D")],
        )


def _bare_snapshot() -> _Snapshot:
    tenant = TenantConfig(
        id="labdemo",
        name="LAB DEMO",
        sedes=[Sede(id="sede-1", name="Centro", labwin_base_url="http://localhost")],
    )
    return _Snapshot(
        conversation_id=uuid.uuid4(),
        tenant=tenant,
        tenant_row_id=uuid.uuid4(),
        wa_phone="5490000000003",
        state=ConversationState.INICIO,
        version=1,
        form=IntakeForm(),
        extraction=None,
        history=[],
        pending=[],
    )


async def test_max_tokens_derives_instead_of_sending_the_cut_text():
    engine = DeskEngine(
        None, llm=TruncatingLLM(), knowledge_for=None, tables=None, tenants_by_slug={}
    )
    outcome = await engine._converse(_bare_snapshot(), [], attempts=0, max_attempts=5)
    assert outcome.derive
    assert outcome.reply == templates.HANDOFF
    assert outcome.transcript[-1]["dropped"] == "max_tokens"


async def test_an_account_failure_in_a_turn_derives_and_carries_the_alert():
    engine = DeskEngine(
        None, llm=AccountRefusedLLM(), knowledge_for=None, tables=None, tenants_by_slug={}
    )
    outcome = await engine._converse(_bare_snapshot(), [], attempts=0, max_attempts=5)
    assert outcome.derive
    assert outcome.reply == templates.HANDOFF
    assert "credit balance" in outcome.model_account


# -- LabWin: a 200 that is not what the contract says ----------------------------


def _labwin(handler) -> LabWinProvider:
    return LabWinProvider(
        "http://labwin.test", client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )


async def test_a_non_json_200_is_a_retryable_labwin_error():
    provider = _labwin(lambda request: httpx.Response(200, text="<html>proxy</html>"))
    with pytest.raises(LabWinError) as caught:
        await provider.fetch_table("Nomen")
    assert caught.value.retryable


async def test_a_non_numeric_numero_is_a_labwin_error():
    provider = _labwin(
        lambda request: httpx.Response(
            200,
            json={
                "State": "Ok",
                "RecordSet": [
                    {
                        "Numero": "A1",
                        "TipoDoc": "0",
                        "HClin": "30111222",
                        "Determinaciones": [{"Abrev": "GLU"}],
                    }
                ],
            },
        )
    )
    with pytest.raises(LabWinError) as caught:
        await provider.find_matching_order("0", "30111222", ["GLU"])
    assert not caught.value.retryable
    assert "non-numeric Numero" in str(caught.value)
