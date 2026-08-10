"""LLMProvider.extract_order tests: vision structured output, base64 image
wiring, per-call timeout, unparsable-output retry, error mapping and the
Langfuse privacy rule (the image itself never reaches a trace).
The Anthropic SDK is mocked — no network, no API key."""

import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import anthropic
import httpx
import pytest

from app.domain.order import OrderExtraction
from app.prompts.extraction import EXTRACTION_SYSTEM_PROMPT
from app.providers.llm import LLMError, LLMProvider

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 50


def sample_extraction() -> OrderExtraction:
    return OrderExtraction(
        is_medical_order=True,
        patient_full_name="PÉREZ, JUAN",
        document_type="DNI",
        document_number="30123456",
        insurer_name="OSDE 210",
        credential_number="12345678901",
        doctor_name="GARCÍA, MARÍA",
        order_date="01/08/2026",
        practices=[{"name": "Glucemia", "abbreviation": "GLU"}],
        illegible_fields=[],
    )


def make_provider(create=None, langfuse=None, max_attempts=2) -> LLMProvider:
    client = MagicMock(spec=anthropic.AsyncAnthropic)
    client.messages = MagicMock()
    client.messages.create = create or AsyncMock()
    return LLMProvider(
        api_key="test",
        vision_model="claude-sonnet-4-5",
        vision_max_tokens=2048,
        vision_timeout_seconds=60.0,
        client=client,
        langfuse=langfuse,
        max_attempts=max_attempts,
    )


def sdk_response(extraction: OrderExtraction | None, raw_text: str | None = None,
                 stop_reason="end_turn"):
    text = raw_text if raw_text is not None else extraction.model_dump_json()
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(input_tokens=800, output_tokens=150),
        stop_reason=stop_reason,
    )


def api_status_error(status_code: int) -> anthropic.APIStatusError:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx.Response(status_code, request=request, json={"error": {"message": "boom"}})
    return anthropic.APIStatusError("boom", response=response, body=None)


async def test_extract_order_parses_and_sends_image_base64():
    extraction = sample_extraction()
    create = AsyncMock(return_value=sdk_response(extraction))
    provider = make_provider(create=create)

    result = await provider.extract_order(PNG_BYTES, "image/png", conversation_id="c1",
                                          tenant_id="galizia")

    assert result == extraction
    kwargs = create.call_args.kwargs
    assert kwargs["model"] == "claude-sonnet-4-5"
    assert kwargs["max_tokens"] == 2048
    assert kwargs["system"] == EXTRACTION_SYSTEM_PROMPT
    assert kwargs["timeout"] == 60.0  # per-call vision timeout, not the chat one
    content = kwargs["messages"][0]["content"]
    assert content[0]["type"] == "image"
    assert content[0]["source"] == {
        "type": "base64",
        "media_type": "image/png",
        "data": base64.b64encode(PNG_BYTES).decode("ascii"),
    }
    assert content[1]["type"] == "text"


async def test_extract_order_rejects_unsupported_media_type_without_api_call():
    create = AsyncMock()
    provider = make_provider(create=create)

    with pytest.raises(LLMError, match="unsupported image media type"):
        await provider.extract_order(PNG_BYTES, "image/heic")
    create.assert_not_called()


async def test_extract_order_retries_unparsable_output_once():
    extraction = sample_extraction()
    create = AsyncMock(
        side_effect=[
            sdk_response(None, raw_text=" ", stop_reason="max_tokens"),
            sdk_response(extraction),
        ]
    )
    provider = make_provider(create=create)

    result = await provider.extract_order(PNG_BYTES, "image/png")

    assert result == extraction
    assert create.call_count == 2


async def test_extract_order_raises_after_repeated_unparsable_output():
    create = AsyncMock(
        return_value=sdk_response(None, raw_text="{not json", stop_reason="end_turn")
    )
    provider = make_provider(create=create)

    with pytest.raises(LLMError, match="unparsable output"):
        await provider.extract_order(PNG_BYTES, "image/png")
    assert create.call_count == 2


async def test_extract_order_maps_api_errors_to_llm_error():
    provider = make_provider(create=AsyncMock(side_effect=api_status_error(500)))

    with pytest.raises(LLMError) as exc_info:
        await provider.extract_order(PNG_BYTES, "image/png")
    assert exc_info.value.retryable is True


async def test_extract_order_langfuse_trace_never_carries_the_image():
    extraction = sample_extraction()
    langfuse = MagicMock()
    generation = langfuse.start_observation.return_value
    create = AsyncMock(return_value=sdk_response(extraction))
    provider = make_provider(create=create, langfuse=langfuse)

    await provider.extract_order(PNG_BYTES, "image/png", conversation_id="c1",
                                 tenant_id="galizia")

    start_kwargs = langfuse.start_observation.call_args.kwargs
    assert start_kwargs["name"] == "extract-order-image"
    assert start_kwargs["model"] == "claude-sonnet-4-5"
    # Privacy rule: media metadata and the parsed output only — the base64
    # image bytes must not appear anywhere in the trace input.
    traced_input = start_kwargs["input"]
    assert traced_input["media_type"] == "image/png"
    assert traced_input["size_bytes"] == len(PNG_BYTES)
    assert base64.b64encode(PNG_BYTES).decode("ascii") not in str(traced_input)
    update_kwargs = generation.update.call_args.kwargs
    assert update_kwargs["output"] == extraction.model_dump()
    assert update_kwargs["usage_details"] == {"input": 800, "output": 150}
    generation.end.assert_called_once()
