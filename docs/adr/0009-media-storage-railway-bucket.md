# ADR 0009 — Media storage: Railway bucket (S3-compatible), derived keys, boto3

**Date:** 2026-08-08 · **Status:** accepted

## Context

F2 needs to store order photos. The closed stack said "media in Cloudflare
R2", but the lab has no Cloudflare account, and provisioning one just for a
bucket is operational overhead with zero gain. Meanwhile `messages` is
append-only by design (no updates ever), so the bucket key of a photo cannot
be "written back" to the message row after upload.

## Decisions

**1. Object storage lives in a Railway bucket, not a new Cloudflare account.**
Railway buckets are private, S3-compatible object storage inside the platform
we already run on ($0.015/GB-month, free operations/egress). Credentials reach
the app as reference variables (`S3_ENDPOINT`, `S3_BUCKET`, `S3_ACCESS_KEY_ID`,
`S3_SECRET_ACCESS_KEY`, `S3_REGION`). The provider (`app/providers/storage.py`)
is plain S3: migrating to Cloudflare R2 later is a three-variable change, no
code change. This amends the "Cloudflare R2" line of the closed stack — the
architectural intent (media in object storage, never in Postgres) is kept.

**2. Bucket keys are derived, never stored.** `media_key(tenant_slug,
wa_message_id, mime_type)` → `{tenant}/{wa_message_id}.{ext}`. Given a message
row, its object is always locatable without writing anything back, so the
message log stays append-only. Re-running the pipeline for the same message
overwrites the same object: uploads are idempotent by construction.
`messages.media_ref` keeps storing Meta's media id — the source needed to
re-download a photo (Meta's download URLs expire within minutes, so the id,
not the URL, is the durable reference).

**3. The S3 client is boto3, wrapped in `asyncio.to_thread`.** boto3 is the
standard, Cloudflare- and Railway-supported client; it is synchronous, and
media volume is low (order photos), so a thread hop is simpler and more
reliable than aiobotocore, which pins botocore versions and routinely
conflicts. Hand-rolling SigV4 signing over httpx was considered and rejected:
custom crypto-adjacent code for zero benefit.

## Consequences

- New runtime dependency: `boto3` (justified in `pyproject.toml`).
- The vision trace in Langfuse records media metadata and the parsed
  extraction only — the image bytes never leave the process beyond the
  Anthropic API and our own bucket (health data).
- Staging bucket `labo-agent-media` created 2026-08-08; production gets its
  own isolated bucket when F2 ships there (each Railway environment has
  separate bucket instances and credentials).
- Serving photos to the operator panel (presigned URLs or an `/admin` proxy
  endpoint) is deliberately out of this increment's scope.
