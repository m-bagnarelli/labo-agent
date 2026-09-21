"""Single gateway to the Anthropic API.

Returns structured proposals only (``TurnProposal``, ``LLMReply``,
``OrderExtraction``, ``DeviationReply``). Never touches conversation state,
LabWin or the outbox. The service layer decides what to do with a proposal.

SDK exceptions become ``LLMError``; inbound turns that into ``DERIVADO_HUMANO``.
Langfuse traces generations when configured: conversation UUID as
``session_id``, tenant as a tag, never a ``user_id`` (the phone must not
leave the process). Vision traces media type and byte size, never the image.
Instrumentation is manual so PHI stays under our control.

``converse`` replays assistant history in the JSON grammar (ADR 0006);
``interpret_turn`` sends a text transcript instead, for the same reason.
"""

import base64
import json
from typing import Literal

import anthropic
import structlog
from langfuse import propagate_attributes
from pydantic import BaseModel, Field

from app.domain.order import OrderExtraction
from app.domain.turn import TurnProposal
from app.prompts.extraction import EXTRACTION_SYSTEM_PROMPT

log = structlog.get_logger(__name__)

# Bound replayed assistant turns: coverage blobs are not the model's phrasing.
MAX_REPLAYED_ASSISTANT_CHARS = 400

SUPPORTED_IMAGE_TYPES = frozenset({"image/jpeg", "image/png", "image/webp", "image/gif"})

EXTRACTION_USER_INSTRUCTION = "Extraé los datos de la orden médica de la imagen."


class LLMError(RuntimeError):
    """The model call failed or returned something unusable.

    ``retryable`` follows transport (rate limit / 5xx / network). The safe
    default for callers is still to hand off to a human.
    """

    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class LLMReply(BaseModel):
    """Conversational structured output. Field descriptions go on the wire."""

    intent: Literal["consulta_general", "fuera_de_alcance", "pedir_humano"] = Field(
        description="consulta_general si el asistente puede responder; fuera_de_alcance si el "
        "tema no tiene nada que ver con el laboratorio (clima, deportes, consejo médico) y "
        "corresponde declinar amablemente sin molestar a nadie; pedir_humano solo si el "
        "paciente pide una persona, está molesto, o es un asunto del laboratorio que el "
        "asistente no puede resolver."
    )
    insurer_mention: str | None = Field(
        default=None,
        description="Obra social o prepaga mencionada por el paciente, tal como la escribió; "
        "null si no mencionó ninguna.",
    )
    reply_text: str = Field(
        description="Mensaje para el paciente en español rioplatense, listo para WhatsApp."
    )


class DeviationReply(BaseModel):
    """Classify a mid-step message that failed the slot parser.

    The model may answer a question; the code decides whether the flow
    advances and appends the re-ask itself.
    """

    kind: Literal["pregunta", "fuera_de_alcance", "otro"] = Field(
        description="pregunta si el paciente está preguntando algo que se puede responder "
        "con los datos del laboratorio; fuera_de_alcance si pregunta algo que no tiene nada "
        "que ver con el laboratorio; otro si es un intento fallido de contestar lo que se le "
        "pidió, un saludo, o algo ininteligible."
    )
    reply_text: str = Field(
        description="Si kind es pregunta, la respuesta en una o dos oraciones. Si kind es "
        "fuera_de_alcance, una oración diciendo que con eso no lo podés ayudar. En ambos "
        "casos español rioplatense, sin saludo y sin repetir la pregunta pendiente. Si kind "
        "es otro, string vacío."
    )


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


_REPLY_FORMAT = _output_format(LLMReply)
_EXTRACTION_FORMAT = _output_format(OrderExtraction)
_DEVIATION_FORMAT = _output_format(DeviationReply)
_TURN_FORMAT = _output_format(TurnProposal)

# Interpreter context window: enough for "sí" / "Wilde", short enough to
# read the new message instead of summarizing the thread.
MAX_TRANSCRIPT_TURNS = 10
NO_HISTORY_TRANSCRIPT = "(no hay mensajes previos)"


def _replay_history(history: list[dict]) -> list[dict]:
    """Reshape stored assistant turns into this call's JSON grammar (ADR 0006).

    Replaying them as prose under grammar-constrained decoding can loop on
    whitespace until ``max_tokens``. Drops leading assistant turns: the
    Messages API requires the first message to be ``user`` (a sliding window
    after ``/reset`` can open on the outbound confirmation).
    """
    start = 0
    while start < len(history) and history[start]["role"] == "assistant":
        start += 1
    reshaped = []
    for turn in history[start:]:
        if turn["role"] != "assistant":
            reshaped.append(turn)
            continue
        content = turn["content"]
        if len(content) > MAX_REPLAYED_ASSISTANT_CHARS:
            content = content[:MAX_REPLAYED_ASSISTANT_CHARS] + "…"
        reshaped.append(
            {
                "role": "assistant",
                "content": json.dumps(
                    {"intent": "consulta_general", "insurer_mention": None, "reply_text": content},
                    ensure_ascii=False,
                ),
            }
        )
    return reshaped


def _transcript(history: list[dict]) -> str:
    """Flatten recent turns into labelled text for the interpreter.

    History is not replayed as real ``assistant`` turns: ``TurnProposal`` is
    a shape no prior turn was written in (ADR 0006).
    """
    lines = []
    for turn in history[-MAX_TRANSCRIPT_TURNS:]:
        speaker = "Paciente" if turn["role"] == "user" else "Laboratorio"
        content = turn["content"] or ""
        if len(content) > MAX_REPLAYED_ASSISTANT_CHARS:
            content = content[:MAX_REPLAYED_ASSISTANT_CHARS] + "…"
        lines.append(f"{speaker}: {content}")
    return "\n".join(lines) or NO_HISTORY_TRANSCRIPT


def interpret_prompt_text(system: str, history: list[dict], user_message: str) -> str:
    """Exact payload ``interpret_turn`` sends, for the operator dossier (ADR 0039)."""
    content = (
        f"Conversación hasta ahora:\n{_transcript(history)}\n\n"
        f"Mensaje nuevo del paciente:\n{user_message}"
    )
    return f"{system}\n\n---\n\n{content}"


def converse_prompt_text(system: str, history: list[dict], user_message: str) -> str:
    """System + replayed history + user turn, matching ``converse``."""
    lines = [system, "", "---", ""]
    for turn in _replay_history(history):
        lines.append(f"{turn['role']}: {turn.get('content') or ''}")
    lines.append(f"user: {user_message}")
    return "\n".join(lines)


class LLMProvider:
    """Anthropic client: Haiku for text, Sonnet vision for order photos.

    ``max_attempts`` retries unparsable JSON only. Transport failures use the
    SDK retry, then become ``LLMError``.
    """

    def __init__(
        self,
        api_key: str,
        model: str = "claude-haiku-4-5",
        max_tokens: int = 1024,
        timeout_seconds: float = 25.0,
        max_attempts: int = 2,
        vision_model: str | None = None,
        vision_max_tokens: int = 2048,
        vision_timeout_seconds: float = 60.0,
        client: anthropic.AsyncAnthropic | None = None,
        langfuse=None,
    ):
        """``vision_model`` None uses the same model as text. Pass ``client``
        to inject a stub."""
        self._client = client or anthropic.AsyncAnthropic(api_key=api_key, timeout=timeout_seconds)
        self._model = model
        self._max_tokens = max_tokens
        self._max_attempts = max_attempts
        self._vision_model = vision_model or model
        self._vision_max_tokens = vision_max_tokens
        self._vision_timeout_seconds = vision_timeout_seconds
        self._langfuse = langfuse

    async def converse(
        self,
        system: str,
        history: list[dict],
        user_message: str,
        conversation_id: str | None = None,
        tenant_id: str | None = None,
    ) -> LLMReply:
        """One conversational turn. Raises ``LLMError`` on any failure.

        ``history`` is ``{"role", "content"}`` in chronological order.
        Unparsable output is retried (``max_attempts``); rate limit / 5xx /
        connection raise immediately — the SDK already retried those.
        """
        messages = [*_replay_history(history), {"role": "user", "content": user_message}]

        for attempt in range(1, self._max_attempts + 1):
            reply = await self._call_once(system, messages, conversation_id, tenant_id, attempt)
            if reply is not None:
                return reply
        raise LLMError(f"model returned unparsable output after {self._max_attempts} attempt(s)")

    async def interpret_turn(
        self,
        system: str,
        history: list[dict],
        user_message: str,
        conversation_id: str | None = None,
        tenant_id: str | None = None,
    ) -> TurnProposal:
        """Read one patient text turn into a ``TurnProposal`` (ADR 0030).

        Data only — no patient-facing sentence. Raises ``LLMError``; the
        caller falls back to deterministic extractors, never to silence.
        """
        content = (
            f"Conversación hasta ahora:\n{_transcript(history)}\n\n"
            f"Mensaje nuevo del paciente:\n{user_message}"
        )
        messages = [{"role": "user", "content": content}]
        for attempt in range(1, self._max_attempts + 1):
            proposal = await self._call_once(
                system,
                messages,
                conversation_id,
                tenant_id,
                attempt,
                name="interpret-turn",
                output_format=_TURN_FORMAT,
                schema=TurnProposal,
            )
            if proposal is not None:
                return proposal
        raise LLMError(
            f"turn interpreter returned unparsable output after {self._max_attempts} attempt(s)"
        )

    async def classify_deviation(
        self,
        system: str,
        user_message: str,
        conversation_id: str | None = None,
        tenant_id: str | None = None,
    ) -> DeviationReply:
        """Was this mid-step message a question, and can we answer it?

        No history: a long transcript invites the model to keep chatting.
        Raises ``LLMError``; the caller counts the attempt, never derives.
        """
        messages = [{"role": "user", "content": user_message}]
        for attempt in range(1, self._max_attempts + 1):
            reply = await self._call_once(
                system,
                messages,
                conversation_id,
                tenant_id,
                attempt,
                name="classify-deviation",
                output_format=_DEVIATION_FORMAT,
                schema=DeviationReply,
            )
            if reply is not None:
                return reply
        raise LLMError(
            f"deviation classifier returned unparsable output after {attempt} attempt(s)"
        )

    async def extract_order(
        self,
        image: bytes,
        media_type: str,
        conversation_id: str | None = None,
        tenant_id: str | None = None,
    ) -> OrderExtraction:
        """Read an order photo into ``OrderExtraction`` (Sonnet vision).

        Unsupported media types raise ``LLMError`` (friendly reply, not retry).
        The image never goes to Langfuse — only type, size and parsed output.
        """
        if media_type not in SUPPORTED_IMAGE_TYPES:
            raise LLMError(f"unsupported image media type: {media_type}")
        messages = [
            {
                "role": "user",
                "content": [
                    {
                        "type": "image",
                        "source": {
                            "type": "base64",
                            "media_type": media_type,
                            "data": base64.b64encode(image).decode("ascii"),
                        },
                    },
                    {"type": "text", "text": EXTRACTION_USER_INSTRUCTION},
                ],
            }
        ]
        for attempt in range(1, self._max_attempts + 1):
            extraction = await self._extract_once(
                messages, media_type, len(image), conversation_id, tenant_id, attempt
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
                generation.update(level="ERROR", status_message=str(exc))
                generation.end()
            raise LLMError(f"transient API failure: {exc}", retryable=True) from exc
        except anthropic.APIStatusError as exc:
            if generation is not None:
                generation.update(level="ERROR", status_message=str(exc))
                generation.end()
            raise LLMError(
                f"API error {exc.status_code}: {exc.message}",
                retryable=exc.status_code >= 500,
            ) from exc
        except Exception as exc:  # noqa: BLE001 — unexpected SDK surprise, still LLMError
            if generation is not None:
                generation.update(level="ERROR", status_message=str(exc))
                generation.end()
            raise LLMError(f"unexpected LLM failure: {exc}") from exc

    @staticmethod
    def _finish_generation(
        generation,
        response,
        parsed: BaseModel | None,
        raw_text: str,
    ) -> None:
        """Close the generation: parsed output, or raw text + WARNING + usage."""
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

    async def _call_once(
        self,
        system: str,
        messages: list[dict],
        conversation_id: str | None,
        tenant_id: str | None,
        attempt: int,
        *,
        name: str = "answer-general-query",
        output_format: dict | None = None,
        schema: type[BaseModel] = LLMReply,
    ) -> BaseModel | None:
        """One text call. Parsed model or None (caller may retry). API → ``LLMError``."""
        generation = self._start_generation(
            name,
            self._model,
            self._max_tokens,
            {"system": system, "messages": messages},
            conversation_id,
            tenant_id,
            attempt,
        )
        response = await self._create_message(
            generation,
            model=self._model,
            max_tokens=self._max_tokens,
            system=system,
            messages=messages,
            output_config={"format": output_format or _REPLY_FORMAT},
        )

        raw_text = next((block.text for block in response.content if block.type == "text"), "")
        try:
            reply = schema.model_validate_json(raw_text)
        except Exception:  # noqa: BLE001 — any parse/validation failure means "retry", not a crash
            reply = None
        self._finish_generation(generation, response, reply, raw_text)

        if reply is None:
            log.warning(
                "llm.unparsable_output",
                conversation_id=conversation_id,
                attempt=attempt,
                stop_reason=response.stop_reason,
                output_tokens=getattr(getattr(response, "usage", None), "output_tokens", None),
            )
        return reply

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
            output_config={"format": _EXTRACTION_FORMAT},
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
