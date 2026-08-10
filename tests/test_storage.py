"""MediaStorage tests: deterministic key derivation and put() error mapping.
The boto3 client is mocked — no network, no bucket."""

from unittest.mock import MagicMock

import pytest
from botocore.exceptions import BotoCoreError, ClientError

from app.providers.storage import MediaStorage, StorageError, media_key


@pytest.mark.parametrize(
    "mime,expected_ext",
    [
        ("image/jpeg", ".jpg"),
        ("image/png", ".png"),
        ("image/webp", ".webp"),
        ("image/gif", ".gif"),
        ("image/heic", ".bin"),  # unknown types get a neutral extension
    ],
)
def test_media_key_is_deterministic(mime, expected_ext):
    key = media_key("galizia", "wamid.abc123", mime)
    assert key == f"galizia/wamid.abc123{expected_ext}"
    # Same inputs → same key: re-running the pipeline overwrites, never duplicates.
    assert media_key("galizia", "wamid.abc123", mime) == key


def make_storage() -> tuple[MediaStorage, MagicMock]:
    client = MagicMock()
    storage = MediaStorage(
        endpoint="https://storage.example",
        bucket="bucket-1",
        access_key_id="k",
        secret_access_key="s",
        client=client,
    )
    return storage, client


def client_error(status: int) -> ClientError:
    return ClientError(
        {"Error": {"Code": "X", "Message": "boom"}, "ResponseMetadata": {"HTTPStatusCode": status}},
        "PutObject",
    )


async def test_put_uploads_with_bucket_key_and_content_type():
    storage, client = make_storage()

    await storage.put("galizia/wamid.1.jpg", b"photo", "image/jpeg")

    client.put_object.assert_called_once_with(
        Bucket="bucket-1", Key="galizia/wamid.1.jpg", Body=b"photo", ContentType="image/jpeg"
    )


async def test_put_server_error_is_retryable():
    storage, client = make_storage()
    client.put_object.side_effect = client_error(500)

    with pytest.raises(StorageError) as exc_info:
        await storage.put("k", b"d", "image/jpeg")
    assert exc_info.value.retryable is True


async def test_put_client_error_is_not_retryable():
    storage, client = make_storage()
    client.put_object.side_effect = client_error(403)

    with pytest.raises(StorageError) as exc_info:
        await storage.put("k", b"d", "image/jpeg")
    assert exc_info.value.retryable is False


async def test_put_network_error_is_retryable():
    storage, client = make_storage()
    client.put_object.side_effect = BotoCoreError()

    with pytest.raises(StorageError) as exc_info:
        await storage.put("k", b"d", "image/jpeg")
    assert exc_info.value.retryable is True
