"""Logging and error reporting setup.

structlog emits JSON so Railway logs stay queryable; every log line in the
inbound pipeline carries conversation_id and wa_message_id for correlation.
Langfuse is wired in F1, when the first LLM call exists.
"""

import logging
import sys

import structlog

from app.config import Settings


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

    if settings.sentry_dsn:
        import sentry_sdk

        sentry_sdk.init(
            dsn=settings.sentry_dsn,
            environment=settings.environment,
            traces_sample_rate=0.1,
            # Patient messages are health data: never ship request bodies.
            send_default_pii=False,
        )
