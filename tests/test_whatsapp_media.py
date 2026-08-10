"""WhatsAppProvider.download_media tests: Meta's two-step flow
(media_id → expiring URL → binary), the size cap and error mapping.
The httpx client is mocked — no network."""

from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.providers.whatsapp import (
    MAX_MEDIA_BYTES,
    DownloadedMedia,
    WhatsAppError,
    WhatsAppProvider,
)

MEDIA_ID = "1234567890"
MEDIA_URL = "https://lookaside.fbsbx.com/whatsapp_business/attachments/?mid=xyz&token=abc"
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 100


def make_provider(request: AsyncMock) -> WhatsAppProvider:
    client = MagicMock(spec=httpx.AsyncClient)
    client.request = request
    return WhatsAppProvider(access_token="token", phone_number_id="PNID", client=client)


def json_response(payload: dict, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=payload)


def binary_response(content: bytes, status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=content)


async def test_download_media_two_step_flow():
    request = AsyncMock(
        side_effect=[
            json_response(
                {"url": MEDIA_URL, "mime_type": "image/jpeg", "file_size": len(JPEG_BYTES)}
            ),
            binary_response(JPEG_BYTES),
        ]
    )
    provider = make_provider(request)

    media = await provider.download_media(MEDIA_ID)

    assert media == DownloadedMedia(
        content=JPEG_BYTES, mime_type="image/jpeg", file_size=len(JPEG_BYTES)
    )
    # Step 1: metadata against the Graph API; step 2: the absolute download URL.
    first, second = request.call_args_list
    assert first.args == ("GET", f"https://graph.facebook.com/v21.0/{MEDIA_ID}")
    assert first.kwargs["headers"]["Authorization"] == "Bearer token"
    assert second.args == ("GET", MEDIA_URL)
    assert second.kwargs["headers"]["Authorization"] == "Bearer token"


async def test_download_media_metadata_without_url_fails():
    provider = make_provider(AsyncMock(return_value=json_response({"mime_type": "image/jpeg"})))

    with pytest.raises(WhatsAppError, match="without url"):
        await provider.download_media(MEDIA_ID)


async def test_download_media_unknown_media_id_is_not_retryable():
    provider = make_provider(AsyncMock(return_value=json_response({"error": "not found"}, 404)))

    with pytest.raises(WhatsAppError) as exc_info:
        await provider.download_media(MEDIA_ID)
    assert exc_info.value.retryable is False


async def test_download_media_upstream_error_is_retryable():
    provider = make_provider(AsyncMock(return_value=json_response({"error": "boom"}, 500)))

    with pytest.raises(WhatsAppError) as exc_info:
        await provider.download_media(MEDIA_ID)
    assert exc_info.value.retryable is True


async def test_download_media_declared_size_over_cap_never_downloads():
    request = AsyncMock(
        return_value=json_response(
            {"url": MEDIA_URL, "mime_type": "image/jpeg", "file_size": MAX_MEDIA_BYTES + 1}
        )
    )
    provider = make_provider(request)

    with pytest.raises(WhatsAppError, match="exceeds cap"):
        await provider.download_media(MEDIA_ID)
    assert request.call_count == 1  # the binary was never fetched


async def test_download_media_actual_size_over_cap_rejected():
    request = AsyncMock(
        side_effect=[
            json_response({"url": MEDIA_URL, "mime_type": "image/jpeg"}),
            binary_response(b"\x00" * (MAX_MEDIA_BYTES + 1)),
        ]
    )
    provider = make_provider(request)

    with pytest.raises(WhatsAppError, match="exceeds cap"):
        await provider.download_media(MEDIA_ID)
