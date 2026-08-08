"""LLMProvider: the single gateway to the Anthropic API.

The LLM proposes, the code disposes (CLAUDE.md §2.1): this provider returns a
*structured* proposal (`LLMReply`) — intent, insurer mention, reply draft —
and never touches state, LabWin or the outbox. Deciding what to do with the
proposal is the service layer's job.

Failures never escape as raw SDK exceptions: everything becomes `LLMError`,
which the inbound service converts into a DERIVADO_HUMANO handoff so no
patient is left without a reply.

Every call is traced to Langfuse as a generation when a client is configured
(see app.observability: the client masks phone numbers before export).
Instrumentation is manual rather than via the OTEL AnthropicInstrumentor the
Langfuse docs suggest: patient messages are health data, and manual
observations keep exact control over what leaves the process (plus no new
dependency, per CLAUDE.md). Traces carry the conversation UUID as session_id
and the tenant as a tag; there is deliberately no user_id — the patient's only
identifier is their phone number, which must never reach Langfuse.

Bug found in staging 2026-08-08: replaying prior assistant turns as plain
prose while forcing this turn's output into a JSON grammar occasionally makes
the model loop on whitespace until max_tokens (~5% of calls, confirmed with a
20-run repro against the exact failing conversation — see
`docs/adr/0006-json-history-replay.md`). `_replay_history` reshapes assistant
turns into the same JSON shape the grammar demands, which cleared 20/20 runs
where the previous version failed 1/20.
"""

import json
from typing import Literal

import anthropic
import structlog
from langfuse import propagate_attributes
from pydantic import BaseModel, Field

log = structlog.get_logger(__name__)

# Cap on replayed assistant turns: avoids feeding long curated coverage text
# back as if it were the model's own natural phrasing, and bounds prompt size.
MAX_REPLAYED_ASSISTANT_CHARS = 400


class LLMError(RuntimeError):
    """The model call failed or returned something unusable. `retryable`
    mirrors the transport semantics (rate limit / 5xx / network vs. the rest);
    the caller may use it, but the safe default is to hand off to a human."""

    def __init__(self, message: str, *, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class LLMReply(BaseModel):
    """Structured proposal from the model. Field descriptions reach the model
    through the output schema, complementing the system prompt."""

    intent: Literal["consulta_general", "pedir_humano"] = Field(
        description="consulta_general si el asistente puede responder; pedir_humano si "
        "corresponde derivar a una persona del laboratorio."
    )
    insurer_mention: str | None = Field(
        default=None,
        description="Obra social o prepaga mencionada por el paciente, tal como la escribió; "
        "null si no mencionó ninguna.",
    )
    reply_text: str = Field(
        description="Mensaje para el paciente en español rioplatense, listo para WhatsApp."
    )


def _build_output_schema() -> dict:
    schema = LLMReply.model_json_schema()
    # Required by output_config.format for object schemas; not implied by
    # Pydantic's own schema export.
    schema["additionalProperties"] = False
    return schema


_OUTPUT_FORMAT = {"type": "json_schema", "schema": _build_output_schema()}


def _replay_history(history: list[dict]) -> list[dict]:
    """Reshape stored assistant turns into the JSON grammar this turn's
    output_config demands. Replaying them as plain prose — a shape the model
    never emits under grammar-constrained decoding — is what triggers the
    whitespace-loop failure this function fixes."""
    reshaped = []
    for turn in history:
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


class LLMProvider:
    """Wraps the Anthropic SDK for conversational turns (Haiku)."""

    def __init__(
        self,
        api_key: str,
        model: str = "claude-haiku-4-5",
        max_tokens: int = 1024,
        timeout_seconds: float = 25.0,
        max_attempts: int = 2,
        client: anthropic.AsyncAnthropic | None = None,
        langfuse=None,
    ):
        self._client = client or anthropic.AsyncAnthropic(api_key=api_key, timeout=timeout_seconds)
        self._model = model
        self._max_tokens = max_tokens
        self._max_attempts = max_attempts
        self._langfuse = langfuse

    async def converse(
        self,
        system: str,
        history: list[dict],
        user_message: str,
        conversation_id: str | None = None,
        tenant_id: str | None = None,
    ) -> LLMReply:
        """One conversational turn. `history` is a list of
        {"role": "user"|"assistant", "content": str} in chronological order;
        `user_message` is the new inbound text. Raises LLMError on any failure.

        One call = one trace (a chatbot turn); turns of the same conversation
        are grouped through session_id = conversation UUID. A degenerate
        unparsable-output attempt is retried once (`max_attempts`); real API
        failures (rate limit, 5xx, connection) raise immediately — the SDK's
        own retry policy already covers those.
        """
        messages = [*_replay_history(history), {"role": "user", "content": user_message}]

        for attempt in range(1, self._max_attempts + 1):
            reply = await self._call_once(system, messages, conversation_id, tenant_id, attempt)
            if reply is not None:
                return reply
        raise LLMError(
            f"model returned unparsable output after {self._max_attempts} attempt(s)"
        )

    async def _call_once(
        self,
        system: str,
        messages: list[dict],
        conversation_id: str | None,
        tenant_id: str | None,
        attempt: int,
    ) -> LLMReply | None:
        """One model call. Returns the parsed reply, or None when the output
        didn't validate (the caller decides whether to retry). Raises
        LLMError for actual API failures."""
        generation = None
        if self._langfuse is not None:
            # propagate_attributes must wrap the root span's creation for the
            # trace-level attributes (session, tags) to apply.
            with propagate_attributes(
                session_id=conversation_id,
                tags=[f"tenant:{tenant_id}"] if tenant_id else None,
            ):
                generation = self._langfuse.start_observation(
                    name="answer-general-query",
                    as_type="generation",
                    model=self._model,
                    model_parameters={"max_tokens": self._max_tokens},
                    input={"system": system, "messages": messages},
                    metadata={"conversation_id": conversation_id, "attempt": attempt},
                )
        try:
            response = await self._client.messages.create(
                model=self._model,
                max_tokens=self._max_tokens,
                system=system,
                messages=messages,
                output_config={"format": _OUTPUT_FORMAT},
            )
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
        except Exception as exc:  # unexpected SDK surprise, translated to LLMError below
            if generation is not None:
                generation.update(level="ERROR", status_message=str(exc))
                generation.end()
            raise LLMError(f"unexpected LLM failure: {exc}") from exc

        raw_text = next((block.text for block in response.content if block.type == "text"), "")
        try:
            reply = LLMReply.model_validate_json(raw_text)
        except Exception:  # noqa: BLE001 — any parse/validation failure means "retry", not a crash
            reply = None

        usage = getattr(response, "usage", None)
        if generation is not None:
            if reply is not None:
                generation.update(
                    output=reply.model_dump(),
                    usage_details={
                        "input": getattr(usage, "input_tokens", 0),
                        "output": getattr(usage, "output_tokens", 0),
                    },
                )
            else:
                generation.update(
                    output=raw_text,
                    level="WARNING",
                    status_message=f"unparsable output (stop_reason={response.stop_reason})",
                    usage_details={
                        "input": getattr(usage, "input_tokens", 0),
                        "output": getattr(usage, "output_tokens", 0),
                    },
                )
            generation.end()

        if reply is None:
            log.warning(
                "llm.unparsable_output",
                conversation_id=conversation_id,
                attempt=attempt,
                stop_reason=response.stop_reason,
                output_tokens=getattr(usage, "output_tokens", None),
            )
        return reply
