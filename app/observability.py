"""Logging, error reporting and LLM tracing setup.

structlog emits JSON to stdout so Railway logs stay queryable. Log lines carry
identifiers (conversation UUID, wa_message_id, outbox id), never the patient's
phone or what they wrote; the outbox worker binds the item's conversation_id
so provider logs inherit it.

Patient messages are health data, so every channel that ships data to a third
party goes through ``app.redact`` (ADR 0092):

- Langfuse traces every LLM call (via LLMProvider). The client's ``mask`` hook
  is ``redact``: phones and digit runs (a DNI) masked, the vision output's
  identity fields replaced, on input, output and metadata alike. Traces carry
  conversation UUIDs, never WhatsApp identities.
- Sentry gets no request bodies and no local variables, and ``before_send``
  runs the redactor over exception messages, breadcrumbs and extras. structlog
  does not go through stdlib ``logging``, so a processor forwards ``error``
  and ``exception`` lines to Sentry; without it a failure in the outbox
  worker, the sweeper or a desk tool would only exist in Railway's logs.
"""

import logging
import sys

import sentry_sdk
import structlog

from app.config import Settings
from app.redact import redact, redact_text

_langfuse = None

# structlog levels that become Sentry events (log.exception logs as "error").
_SENTRY_LEVELS = frozenset({"error", "critical"})
# Event-dict keys that are not context for the Sentry event.
_NOT_EXTRA = frozenset({"event", "level", "exc_info", "stack_info", "timestamp"})


def get_langfuse():
    """The process-wide Langfuse client, or None when keys are not configured
    (tracing is then a no-op in LLMProvider)."""
    return _langfuse


def _exception_of(exc_info) -> BaseException | None:
    """The exception a structlog ``exc_info`` points at, if any."""
    if exc_info is True:
        return sys.exc_info()[1]
    if isinstance(exc_info, BaseException):
        return exc_info
    if isinstance(exc_info, tuple) and len(exc_info) == 3:
        return exc_info[1]
    return None


def forward_errors_to_sentry(logger, method_name, event_dict):
    """structlog processor: an ``error`` or ``exception`` line also becomes a
    Sentry event — the exception when there is one, else the event name as
    a message. The other fields go as extras (redacted by ``before_send``).

    Only installed when Sentry is configured. An exception the request
    integration also captures (logged, then re-raised) is dropped by
    Sentry's dedupe, so it is reported once.
    """
    level = event_dict.get("level")
    if level not in _SENTRY_LEVELS:
        return event_dict
    name = str(event_dict.get("event"))
    extras = {key: value for key, value in event_dict.items() if key not in _NOT_EXTRA}
    try:
        error = _exception_of(event_dict.get("exc_info"))
        if error is not None:
            sentry_sdk.capture_exception(error, extras=extras, tags={"log_event": name})
        else:
            sentry_sdk.capture_message(name, level=level, extras=extras, tags={"log_event": name})
    except Exception:  # noqa: BLE001 — reporting must never break logging
        pass
    return event_dict


def _redact_breadcrumbs(event: dict) -> None:
    breadcrumbs = event.get("breadcrumbs")
    crumbs = breadcrumbs.get("values") if isinstance(breadcrumbs, dict) else breadcrumbs
    for crumb in crumbs or []:
        if isinstance(crumb.get("message"), str):
            crumb["message"] = redact_text(crumb["message"])
        if "data" in crumb:
            crumb["data"] = redact(crumb["data"])


def scrub_sentry_event(event: dict, hint=None) -> dict:
    """Sentry ``before_send`` / ``before_send_transaction``: no request body,
    cookies or frame variables, and the redactor over every text that can
    carry what a patient wrote (exception messages, log messages,
    breadcrumbs, extras, the URL)."""
    request = event.get("request")
    if isinstance(request, dict):
        request.pop("data", None)
        request.pop("cookies", None)
        for key in ("url", "query_string"):
            if isinstance(request.get(key), str):
                request[key] = redact_text(request[key])
    for value in (event.get("exception") or {}).get("values") or []:
        if isinstance(value.get("value"), str):
            value["value"] = redact_text(value["value"])
        for frame in (value.get("stacktrace") or {}).get("frames") or []:
            frame.pop("vars", None)
    if isinstance(event.get("message"), str):
        event["message"] = redact_text(event["message"])
    logentry = event.get("logentry")
    if isinstance(logentry, dict):
        for key in ("message", "formatted"):
            if isinstance(logentry.get(key), str):
                logentry[key] = redact_text(logentry[key])
        if "params" in logentry:
            logentry["params"] = redact(logentry["params"])
    _redact_breadcrumbs(event)
    if "extra" in event:
        event["extra"] = redact(event["extra"])
    return event


def configure_observability(settings: Settings) -> None:
    logging.basicConfig(format="%(message)s", stream=sys.stdout, level=logging.INFO)
    processors = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
    ]
    if settings.sentry_dsn:
        # Before format_exc_info, which turns exc_info into text.
        processors.append(forward_errors_to_sentry)
    processors += [
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        # Railway renders JSON logs by their "message" field; structlog's
        # default "event" key would show up as a blank line.
        structlog.processors.EventRenamer("message"),
        structlog.processors.JSONRenderer(),
    ]
    structlog.configure(
        processors=processors,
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
            mask=redact,
        )

    if settings.sentry_dsn:
        sentry_sdk.init(
            dsn=settings.sentry_dsn,
            environment=settings.environment,
            traces_sample_rate=0.1,
            # Patient messages are health data. send_default_pii=False alone
            # does not stop the Starlette integration from attaching the JSON
            # request body (the WhatsApp webhook payload), nor frame locals.
            send_default_pii=False,
            max_request_body_size="never",
            include_local_variables=False,
            before_send=scrub_sentry_event,
            before_send_transaction=scrub_sentry_event,
        )
