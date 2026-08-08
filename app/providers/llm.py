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
"""

from typing import Literal

import anthropic
import structlog
from langfuse import propagate_attributes
from pydantic import BaseModel, Field

log = structlog.get_logger(__name__)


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


class LLMProvider:
    """Wraps the Anthropic SDK for conversational turns (Haiku)."""

    def __init__(
        self,
        api_key: str,
        model: str = "claude-haiku-4-5",
        max_tokens: int = 1024,
        client: anthropic.AsyncAnthropic | None = None,
        langfuse=None,
    ):
        self._client = client or anthropic.AsyncAnthropic(api_key=api_key)
        self._model = model
        self._max_tokens = max_tokens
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
        are grouped through session_id = conversation UUID.
        """
        messages = [*history, {"role": "user", "content": user_message}]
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
                    metadata={"conversation_id": conversation_id},
                )
        try:
            response = await self._client.messages.parse(
                model=self._model,
                max_tokens=self._max_tokens,
                system=system,
                messages=messages,
                output_format=LLMReply,
            )
            reply = response.parsed_output
            if reply is None:
                raise LLMError(f"model returned no parsable output (stop_reason="
                               f"{getattr(response, 'stop_reason', None)})")
            if generation is not None:
                usage = getattr(response, "usage", None)
                generation.update(
                    output=reply.model_dump(),
                    usage_details={
                        "input": getattr(usage, "input_tokens", 0),
                        "output": getattr(usage, "output_tokens", 0),
                    },
                )
            return reply
        except LLMError:
            if generation is not None:
                generation.update(level="ERROR", status_message="unparsable output")
            raise
        except (anthropic.APIConnectionError, anthropic.RateLimitError) as exc:
            if generation is not None:
                generation.update(level="ERROR", status_message=str(exc))
            raise LLMError(f"transient API failure: {exc}", retryable=True) from exc
        except anthropic.APIStatusError as exc:
            if generation is not None:
                generation.update(level="ERROR", status_message=str(exc))
            raise LLMError(
                f"API error {exc.status_code}: {exc.message}",
                retryable=exc.status_code >= 500,
            ) from exc
        except Exception as exc:  # schema validation, unexpected SDK surprises
            if generation is not None:
                generation.update(level="ERROR", status_message=str(exc))
            raise LLMError(f"unexpected LLM failure: {exc}") from exc
        finally:
            if generation is not None:
                generation.end()
