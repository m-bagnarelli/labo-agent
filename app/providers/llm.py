"""Single gateway to the Anthropic API.

Two calls: ``desk_turn`` (one step of the desk's tool loop — the engine owns
the loop, ADR 0061) and ``extract_order`` (vision → ``OrderExtraction``).
Never touches conversation state, LabWin or the outbox.

SDK exceptions become ``LLMError`` with ``retryable`` for transport and 5xx
failures; the turn runtime retries those before deriving. The SDK itself
retries once (``max_retries``): the outbox already retries with backoff, and
every SDK retry lengthens the worst case the outbox lease has to cover.

Langfuse traces generations when configured: conversation UUID as
``session_id``, tenant as a tag, never a ``user_id`` (the phone must not
leave the process). The client's ``mask`` hook (``app.redact.redact``,
ADR 0092) redacts every input, output and metadata payload: phones and digit
runs (a DNI typed in the chat) masked, and the vision output's identity
fields (``patient_full_name``, ``document_number``, ...) replaced, parsed or
raw. Vision traces media type and byte size, never the image.
"""

import base64

import anthropic
import structlog
from langfuse import propagate_attributes
from pydantic import BaseModel

from app.domain.order import OrderExtraction
from app.prompts.extraction import EXTRACTION_SYSTEM_PROMPT
from app.redact import redact_text

log = structlog.get_logger(__name__)

SUPPORTED_IMAGE_TYPES = frozenset({"image/jpeg", "image/png", "image/webp", "image/gif"})
PDF_MEDIA_TYPE = "application/pdf"

EXTRACTION_USER_INSTRUCTION = "Extraé los datos de la orden médica."


class LLMError(RuntimeError):
    """The model call failed or returned something unusable.

    ``retryable`` follows transport (rate limit / 5xx / network). The safe
    default for callers is still to hand off to a human. ``account``: Anthropic
    refuses our account, not the request (no credits, a bad key, a model we
    may not use), so every call fails until someone fixes it.
    """

    def __init__(self, message: str, *, retryable: bool = False, account: bool = False):
        super().__init__(message)
        self.retryable = retryable
        self.account = account


# Statuses about our key or configuration, never about the request's content.
_ACCOUNT_STATUSES = frozenset({401, 403, 404})


def _is_account_failure(exc: anthropic.APIStatusError) -> bool:
    """Running out of credits comes back as a plain 400 invalid_request_error,
    told apart from a bad request only by its message."""
    if exc.status_code in _ACCOUNT_STATUSES:
        return True
    return exc.status_code == 400 and "credit balance" in str(exc.message).lower()


# Keywords Anthropic structured outputs reject (HTTP 400). Pydantic emits
# them from Field(ge=0) etc.; we strip them on the wire and keep them at parse.
# https://docs.anthropic.com/en/docs/build-with-claude/structured-outputs
_UNSUPPORTED_CONSTRAINTS = frozenset(
    {
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minLength",
        "maxLength",
        "pattern",
        "maxItems",
        "uniqueItems",
        "minProperties",
        "maxProperties",
    }
)
_SUPPORTED_STRING_FORMATS = frozenset(
    {
        "date-time",
        "time",
        "date",
        "duration",
        "email",
        "hostname",
        "uri",
        "ipv4",
        "ipv6",
        "uuid",
    }
)
# Recurse into values only — a property may be named "minimum".
_SCHEMA_CHILD_MAPS = frozenset({"properties", "$defs", "definitions"})


def _is_number(value) -> bool:
    """JSON-schema numeric, excluding bool (a subclass of int)."""
    return isinstance(value, int | float) and not isinstance(value, bool)


def _constraint_hint(keyword: str, value) -> str | None:
    """Spanish hint folded into ``description`` so the model still sees the rule."""
    if keyword == "minimum":
        return f"Debe ser mayor o igual a {value}."
    if keyword == "maximum":
        return f"Debe ser menor o igual a {value}."
    if keyword == "exclusiveMinimum":
        return f"Debe ser mayor que {value}." if _is_number(value) else None
    if keyword == "exclusiveMaximum":
        return f"Debe ser menor que {value}." if _is_number(value) else None
    if keyword == "multipleOf":
        return f"Debe ser múltiplo de {value}."
    if keyword == "minLength":
        return f"Debe tener al menos {value} caracteres."
    if keyword == "maxLength":
        return f"Debe tener como máximo {value} caracteres."
    if keyword == "pattern":
        return f"Debe coincidir con el patrón {value}."
    if keyword == "minItems":
        return f"Debe tener al menos {value} elementos."
    if keyword == "maxItems":
        return f"Debe tener como máximo {value} elementos."
    if keyword == "uniqueItems" and value:
        return "Los elementos no se repiten."
    if keyword == "minProperties":
        return f"Debe tener al menos {value} propiedades."
    if keyword == "maxProperties":
        return f"Debe tener como máximo {value} propiedades."
    if keyword == "format":
        return f"Formato: {value}."
    return None


def _fold_constraints(node: dict) -> None:
    """Strip unsupported keywords from one schema node; keep the meaning in
    description. Draft-07 ``exclusive*`` is a boolean next to min/max;
    2020-12 uses a numeric exclusive bound."""
    hints: list[str] = []
    exclusive_min = node.pop("exclusiveMinimum", None)
    exclusive_max = node.pop("exclusiveMaximum", None)
    minimum = node.pop("minimum", None)
    maximum = node.pop("maximum", None)

    if exclusive_min is True and minimum is not None:
        hints.append(f"Debe ser mayor que {minimum}.")
    else:
        if _is_number(exclusive_min):
            hint = _constraint_hint("exclusiveMinimum", exclusive_min)
            if hint:
                hints.append(hint)
        if minimum is not None:
            hint = _constraint_hint("minimum", minimum)
            if hint:
                hints.append(hint)

    if exclusive_max is True and maximum is not None:
        hints.append(f"Debe ser menor que {maximum}.")
    else:
        if _is_number(exclusive_max):
            hint = _constraint_hint("exclusiveMaximum", exclusive_max)
            if hint:
                hints.append(hint)
        if maximum is not None:
            hint = _constraint_hint("maximum", maximum)
            if hint:
                hints.append(hint)

    min_items = node.get("minItems")
    if min_items is not None and min_items not in (0, 1):
        hint = _constraint_hint("minItems", node.pop("minItems"))
        if hint:
            hints.append(hint)
    fmt = node.get("format")
    if fmt is not None and fmt not in _SUPPORTED_STRING_FORMATS:
        hint = _constraint_hint("format", node.pop("format"))
        if hint:
            hints.append(hint)

    for key in list(node):
        if key in _UNSUPPORTED_CONSTRAINTS:
            hint = _constraint_hint(key, node.pop(key))
            if hint:
                hints.append(hint)

    extra = " ".join(h for h in hints if h)
    if extra:
        existing = node.get("description")
        node["description"] = f"{existing} {extra}" if existing else extra


def _strict_objects(node) -> None:
    """Set ``additionalProperties=False`` on every object, including ``$defs``.

    Anthropic requires it on each object; Pydantic's export leaves nested
    models untouched.
    """
    if isinstance(node, dict):
        if node.get("type") == "object":
            node["additionalProperties"] = False
        for value in node.values():
            _strict_objects(value)
    elif isinstance(node, list):
        for item in node:
            _strict_objects(item)


def _sanitize_schema(node) -> None:
    """Remove keywords Anthropic rejects from a JSON Schema tree.

    Pydantic constraints stay on the model for parse-time validation; they
    must not go on the wire (``output_config.format`` 400s on them).
    """
    if isinstance(node, dict):
        _fold_constraints(node)
        for key, value in node.items():
            if key in _SCHEMA_CHILD_MAPS and isinstance(value, dict):
                for child in value.values():
                    _sanitize_schema(child)
            else:
                _sanitize_schema(value)
    elif isinstance(node, list):
        for item in node:
            _sanitize_schema(item)


def _output_format(model: type[BaseModel]) -> dict:
    """Anthropic ``output_config.format`` for one Pydantic model."""
    schema = model.model_json_schema()
    _sanitize_schema(schema)
    _strict_objects(schema)
    return {"type": "json_schema", "schema": schema}


_EXTRACTION_FORMAT = _output_format(OrderExtraction)


class LLMProvider:
    """Anthropic client: the desk model with tools, Sonnet vision for photos.

    ``max_attempts`` retries unparsable vision JSON only. Transport failures
    use the SDK retry (``max_retries``, one by default), then become
    ``LLMError``. `OUTBOX_LEASE_SECONDS` is sized from these numbers
    (`app/config.py`).
    """

    def __init__(
        self,
        api_key: str,
        model: str = "claude-sonnet-5",
        max_tokens: int = 4096,
        timeout_seconds: float = 45.0,
        effort: str | None = "low",
        max_attempts: int = 2,
        vision_model: str | None = None,
        vision_effort: str | None = None,
        vision_max_tokens: int = 2048,
        vision_timeout_seconds: float = 60.0,
        max_retries: int = 1,
        client: anthropic.AsyncAnthropic | None = None,
        langfuse=None,
    ):
        """``vision_model`` None uses the same model as text. ``vision_effort``
        None sends no effort (required for models without it, like Sonnet
        4.5). Pass ``client`` to inject a stub."""
        self._client = client or anthropic.AsyncAnthropic(
            api_key=api_key, timeout=timeout_seconds, max_retries=max_retries
        )
        self._model = model
        self._max_tokens = max_tokens
        self._effort = effort
        self._max_attempts = max_attempts
        self._vision_model = vision_model or model
        self._vision_output_config = {"format": _EXTRACTION_FORMAT}
        if vision_effort:
            self._vision_output_config["effort"] = vision_effort
        self._vision_max_tokens = vision_max_tokens
        self._vision_timeout_seconds = vision_timeout_seconds
        self._langfuse = langfuse

    async def desk_turn(
        self,
        *,
        system: str,
        messages: list[dict],
        tools: list[dict],
        conversation_id: str | None = None,
        tenant_id: str | None = None,
        step: int = 1,
    ) -> anthropic.types.Message:
        """One model step of a desk turn. Raises ``LLMError``.

        The system prompt (and the tools rendered before it) carry a cache
        breakpoint; top-level ``cache_control`` also caches the append-only
        history up to the newest block.
        """
        generation = self._start_generation(
            "desk-turn",
            self._model,
            self._max_tokens,
            {"system": system, "messages": _jsonable(messages)},
            conversation_id,
            tenant_id,
            step,
        )
        kwargs: dict = {
            "model": self._model,
            "max_tokens": self._max_tokens,
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "messages": messages,
            "tools": tools,
            "cache_control": {"type": "ephemeral"},
        }
        if self._effort:
            kwargs["output_config"] = {"effort": self._effort}
        response = await self._create_message(generation, **kwargs)
        if generation is not None:
            usage = response.usage
            generation.update(
                output=_jsonable([block for block in response.content]),
                usage_details={
                    "input": usage.input_tokens,
                    "output": usage.output_tokens,
                    "cache_read_input_tokens": getattr(usage, "cache_read_input_tokens", 0) or 0,
                    # Cache writes bill above the input rate; without this key
                    # Langfuse undercounts every turn that extends the cache.
                    "cache_creation_input_tokens": (
                        getattr(usage, "cache_creation_input_tokens", 0) or 0
                    ),
                },
                metadata={"stop_reason": response.stop_reason},
            )
            generation.end()
        return response

    async def extract_order(
        self,
        content: bytes,
        media_type: str,
        conversation_id: str | None = None,
        tenant_id: str | None = None,
    ) -> OrderExtraction:
        """Read an order photo or PDF into ``OrderExtraction`` (Sonnet vision).

        A PDF goes as a ``document`` block; the API rejects a corrupt,
        encrypted or too long one with a 4xx, which is not retried — the
        patient is asked for another, like an unsupported media type.
        The file never goes to Langfuse — only type, size and the redacted parsed output.
        """
        if media_type == PDF_MEDIA_TYPE:
            block_type = "document"
        elif media_type in SUPPORTED_IMAGE_TYPES:
            block_type = "image"
        else:
            raise LLMError(f"unsupported order media type: {media_type}")
        messages = [
            {
                "role": "user",
                "content": [
                    {
                        "type": block_type,
                        "source": {
                            "type": "base64",
                            "media_type": media_type,
                            "data": base64.b64encode(content).decode("ascii"),
                        },
                    },
                    {"type": "text", "text": EXTRACTION_USER_INSTRUCTION},
                ],
            }
        ]
        for attempt in range(1, self._max_attempts + 1):
            extraction = await self._extract_once(
                messages, media_type, len(content), conversation_id, tenant_id, attempt
            )
            if extraction is not None:
                return extraction
        raise LLMError(f"vision returned unparsable output after {self._max_attempts} attempt(s)")

    def _start_generation(
        self,
        name: str,
        model: str,
        max_tokens: int,
        langfuse_input: dict,
        conversation_id: str | None,
        tenant_id: str | None,
        attempt: int,
    ):
        """Open a Langfuse generation, or None when tracing is off.

        ``propagate_attributes`` must wrap span creation so session/tags
        land on the trace.
        """
        if self._langfuse is None:
            return None
        with propagate_attributes(
            session_id=conversation_id,
            tags=[f"tenant:{tenant_id}"] if tenant_id else None,
        ):
            return self._langfuse.start_observation(
                name=name,
                as_type="generation",
                model=model,
                model_parameters={"max_tokens": max_tokens},
                input=langfuse_input,
                metadata={"conversation_id": conversation_id, "attempt": attempt},
            )

    async def _create_message(self, generation, **kwargs) -> anthropic.types.Message:
        """One ``messages.create``. Every SDK failure becomes ``LLMError``."""
        try:
            return await self._client.messages.create(**kwargs)
        except (anthropic.APIConnectionError, anthropic.RateLimitError) as exc:
            if generation is not None:
                generation.update(level="ERROR", status_message=redact_text(str(exc)))
                generation.end()
            raise LLMError(f"transient API failure: {exc}", retryable=True) from exc
        except anthropic.APIStatusError as exc:
            if generation is not None:
                generation.update(level="ERROR", status_message=redact_text(str(exc)))
                generation.end()
            raise LLMError(
                f"API error {exc.status_code}: {exc.message}",
                retryable=exc.status_code >= 500,
                account=_is_account_failure(exc),
            ) from exc
        except Exception as exc:  # unexpected SDK surprise, still LLMError
            if generation is not None:
                generation.update(level="ERROR", status_message=redact_text(str(exc)))
                generation.end()
            raise LLMError(f"unexpected LLM failure: {exc}") from exc

    @staticmethod
    def _finish_generation(
        generation,
        response,
        parsed: BaseModel | None,
        raw_text: str,
    ) -> None:
        """Close the generation: parsed output, or raw text + WARNING + usage.
        Both reach Langfuse through its ``mask`` hook, which redacts the
        patient's identity fields (``app.redact``)."""
        if generation is None:
            return
        usage = getattr(response, "usage", None)
        usage_details = {
            "input": getattr(usage, "input_tokens", 0),
            "output": getattr(usage, "output_tokens", 0),
        }
        if parsed is not None:
            generation.update(output=parsed.model_dump(), usage_details=usage_details)
        else:
            generation.update(
                output=raw_text,
                level="WARNING",
                status_message=f"unparsable output (stop_reason={response.stop_reason})",
                usage_details=usage_details,
            )
        generation.end()

    async def _extract_once(
        self,
        messages: list[dict],
        media_type: str,
        size_bytes: int,
        conversation_id: str | None,
        tenant_id: str | None,
        attempt: int,
    ) -> OrderExtraction | None:
        """One vision call. Same contract as ``_call_once``. Input excludes the image."""
        generation = self._start_generation(
            "extract-order-image",
            self._vision_model,
            self._vision_max_tokens,
            {
                "system": EXTRACTION_SYSTEM_PROMPT,
                "media_type": media_type,
                "size_bytes": size_bytes,
                "instruction": EXTRACTION_USER_INSTRUCTION,
            },
            conversation_id,
            tenant_id,
            attempt,
        )
        response = await self._create_message(
            generation,
            model=self._vision_model,
            max_tokens=self._vision_max_tokens,
            system=EXTRACTION_SYSTEM_PROMPT,
            messages=messages,
            output_config=self._vision_output_config,
            timeout=self._vision_timeout_seconds,
        )

        raw_text = next((block.text for block in response.content if block.type == "text"), "")
        try:
            extraction = OrderExtraction.model_validate_json(raw_text)
        except Exception:  # noqa: BLE001 — any parse/validation failure means "retry", not a crash
            extraction = None
        self._finish_generation(generation, response, extraction, raw_text)

        if extraction is None:
            log.warning(
                "llm.unparsable_vision_output",
                conversation_id=conversation_id,
                attempt=attempt,
                stop_reason=response.stop_reason,
            )
        return extraction


def _jsonable(value):
    """SDK content blocks → plain JSON for tracing."""
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return value
