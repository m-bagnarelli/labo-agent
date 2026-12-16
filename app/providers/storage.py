"""Media object storage: the single gateway to the S3-compatible bucket.

Order photos live in a Railway bucket in deployed environments; the same
client works against Cloudflare R2 by changing endpoint/credentials, so
nothing here is platform-specific (ADR 0009).

boto3 is synchronous: calls run in ``asyncio.to_thread``. Media volume is low
(order photos), so a thread hop beats aiobotocore's fragile botocore pinning
(dependency justification in pyproject.toml).
"""

import asyncio

import boto3
import structlog
from botocore.exceptions import BotoCoreError, ClientError

log = structlog.get_logger(__name__)

_MIME_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "application/pdf": ".pdf",
}


def media_key_candidates(tenant_slug: str, wa_message_id: str) -> list[str]:
    """Every key an object for this message could have been stored under.

    `media_key` folds the mime type into an extension, and that mime type is
    not persisted (ADR 0009: keys are derived, never stored). Readers that only
    have the message row recover the object by trying each known extension.
    """
    return [
        f"{tenant_slug}/{wa_message_id}{extension}"
        for extension in [*_MIME_EXTENSIONS.values(), ".bin"]
    ]


def media_key(tenant_slug: str, wa_message_id: str, mime_type: str) -> str:
    """Deterministic object key for an inbound media message.

    ``messages`` is append-only (never updated), so the bucket key is derived
    from the message, not stored: given the message row, the object is always
    locatable. Re-running the pipeline for the same message overwrites the
    same object — uploads are naturally idempotent.
    """
    extension = _MIME_EXTENSIONS.get(mime_type, ".bin")
    return f"{tenant_slug}/{wa_message_id}{extension}"


class StorageError(RuntimeError):
    """A bucket operation failed. `retryable` mirrors HTTP semantics
    (5xx/network yes, 4xx no) so callers can decide whether to retry."""

    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class MediaStorage:
    """Uploads to one S3-compatible bucket."""

    def __init__(
        self,
        *,
        endpoint: str,
        bucket: str,
        access_key_id: str,
        secret_access_key: str,
        region: str = "auto",
        client=None,
    ):
        self._bucket = bucket
        self._client = client or boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_access_key,
            region_name=region,
        )

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        """Store an object, overwriting any existing one with the same key."""
        try:
            await asyncio.to_thread(
                self._client.put_object,
                Bucket=self._bucket,
                Key=key,
                Body=data,
                ContentType=content_type,
            )
        except ClientError as exc:
            status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
            raise StorageError(
                f"put {key} rejected ({status}): {exc}", retryable=bool(status and status >= 500)
            ) from exc
        except BotoCoreError as exc:  # network-level failure: worth retrying
            raise StorageError(f"put {key} failed: {exc}", retryable=True) from exc
        log.info("storage.put", key=key, bytes=len(data))

    async def exists(self, key: str) -> bool:
        """Whether an object is present. Used to recover which extension a
        stored object got: the mime type it was derived from is not persisted
        anywhere (ADR 0009 keeps keys derived, never stored)."""
        try:
            await asyncio.to_thread(self._client.head_object, Bucket=self._bucket, Key=key)
        except ClientError:
            return False
        except BotoCoreError as exc:
            raise StorageError(f"head {key} failed: {exc}", retryable=True) from exc
        return True

    async def presigned_url(
        self, key: str, *, expires_in: int = 300, filename: str | None = None
    ) -> str:
        """Time-limited read URL for an object.

        Lets the operator panel render order photos without the bucket being
        public and without proxying bytes through the app. The default expiry
        is short: the URL is generated per page render, and a leaked one should
        stop working quickly. `filename` makes the browser save the object
        under that name (a LabWin TXT, ADR 0109).
        """
        params = {"Bucket": self._bucket, "Key": key}
        if filename:
            params["ResponseContentDisposition"] = f'attachment; filename="{filename}"'
        try:
            url = await asyncio.to_thread(
                self._client.generate_presigned_url,
                "get_object",
                Params=params,
                ExpiresIn=expires_in,
            )
        except (BotoCoreError, ClientError) as exc:
            raise StorageError(f"presign {key} failed: {exc}") from exc
        return url
