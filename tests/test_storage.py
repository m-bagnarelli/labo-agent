"""MediaStorage tests: deterministic key derivation and put() error mapping.
The boto3 client is mocked — no network, no bucket."""

from unittest.mock import MagicMock

import pytest
from botocore.exceptions import BotoCoreError, ClientError

from app.providers.storage import (
    MediaStorage,
    StorageError,
    media_key,
    media_key_candidates,
)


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


async def test_presigned_url_signs_a_time_limited_get():
    storage, client = make_storage()
    client.generate_presigned_url.return_value = "https://storage.example/signed"

    url = await storage.presigned_url("galizia/wamid.1.jpg", expires_in=120)

    assert url == "https://storage.example/signed"
    client.generate_presigned_url.assert_called_once_with(
        "get_object",
        Params={"Bucket": "bucket-1", "Key": "galizia/wamid.1.jpg"},
        ExpiresIn=120,
    )


async def test_presigned_url_expires_in_five_minutes_by_default():
    storage, client = make_storage()
    client.generate_presigned_url.return_value = "https://storage.example/signed"

    await storage.presigned_url("k")

    assert client.generate_presigned_url.call_args.kwargs["ExpiresIn"] == 300


async def test_presigned_url_failure_raises_storage_error():
    storage, client = make_storage()
    client.generate_presigned_url.side_effect = BotoCoreError()

    with pytest.raises(StorageError):
        await storage.presigned_url("k")


async def test_exists_is_true_when_head_succeeds():
    storage, client = make_storage()

    assert await storage.exists("galizia/wamid.1.jpg") is True
    client.head_object.assert_called_once_with(Bucket="bucket-1", Key="galizia/wamid.1.jpg")


async def test_exists_is_false_for_a_missing_object():
    storage, client = make_storage()
    client.head_object.side_effect = client_error(404)

    assert await storage.exists("nope") is False


async def test_exists_network_failure_raises_rather_than_reporting_absent():
    """A network blip must not be reported as "the photo is not there"."""
    storage, client = make_storage()
    client.head_object.side_effect = BotoCoreError()

    with pytest.raises(StorageError):
        await storage.exists("k")


def test_media_key_candidates_cover_every_extension_media_key_can_produce():
    candidates = media_key_candidates("galizia", "wamid.abc")
    for mime in ["image/jpeg", "image/png", "image/webp", "image/gif", "image/heic"]:
        assert media_key("galizia", "wamid.abc", mime) in candidates
