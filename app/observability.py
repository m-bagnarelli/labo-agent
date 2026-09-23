"""Logging, error reporting and LLM tracing setup.

structlog emits JSON so Railway logs stay queryable; every log line in the
inbound pipeline carries conversation_id and wa_message_id for correlation.

Langfuse traces every LLM call (via LLMProvider). Patient messages are health
data: the client is configured with a masking hook that redacts phone numbers
before anything leaves the process, and traces carry conversation UUIDs, never
WhatsApp identities.
"""

import logging
import re
import sys

import structlog

from app.config import Settings

_langfuse = None

# WhatsApp ids and Argentine phones: 10-15 digits, optional +, ignoring spaces/dashes.
_PHONE_RE = re.compile(r"\+?\d[\d\s\-]{8,14}\d")


def mask_sensitive(data):
    """Langfuse masking hook: redact phone-number-shaped substrings anywhere
    in the traced payload. Recurses through dicts and lists."""
    if isinstance(data, str):
        return _PHONE_RE.sub("[tel]", data)
    if isinstance(data, dict):
        return {key: mask_sensitive(value) for key, value in data.items()}
    if isinstance(data, list):
        return [mask_sensitive(item) for item in data]
    return data


# Any digit run, tolerating the dots/spaces Argentines write inside one
# number ("30.111.222"), so a DNI is masked whole.
_DIGIT_RUN_RE = re.compile(r"\d+(?:[. ]\d{3})+|\d+")


def mask_digit_runs(data):
    """Replace every digit run with `[num]`, recursively. For payloads kept
    for operators (turn_debug), where a DNI must never be stored in clear."""
    if isinstance(data, str):
        return _DIGIT_RUN_RE.sub("[num]", data)
    if isinstance(data, dict):
        return {key: mask_digit_runs(value) for key, value in data.items()}
    if isinstance(data, list):
        return [mask_digit_runs(item) for item in data]
    return data


def get_langfuse():
    """The process-wide Langfuse client, or None when keys are not configured
    (tracing is then a no-op in LLMProvider)."""
    return _langfuse


def configure_observability(settings: Settings) -> None:
    logging.basicConfig(format="%(message)s", stream=sys.stdout, level=logging.INFO)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            # Railway renders JSON logs by their "message" field; structlog's
            # default "event" key would show up as a blank line.
            structlog.processors.EventRenamer("message"),
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.INFO),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )

    global _langfuse
    if settings.langfuse_public_key and settings.langfuse_secret_key:
        from langfuse import Langfuse

        _langfuse = Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_host,
            environment=settings.environment,
            mask=mask_sensitive,
        )

    if settings.sentry_dsn:
        import sentry_sdk

        sentry_sdk.init(
            dsn=settings.sentry_dsn,
            environment=settings.environment,
            traces_sample_rate=0.1,
            # Patient messages are health data: never ship request bodies.
            send_default_pii=False,
        )
