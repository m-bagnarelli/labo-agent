"""LLMProvider unit tests: structured parsing, error mapping to LLMError,
Langfuse generation lifecycle, and the masking hook. The Anthropic SDK is
mocked — no network, no API key."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import anthropic
import httpx
import pytest

from app.observability import mask_sensitive
from app.prompts.consulta_general import build_system_prompt
from app.providers.llm import LLMError, LLMProvider, LLMReply


def make_provider(parse=None, langfuse=None) -> LLMProvider:
    client = MagicMock(spec=anthropic.AsyncAnthropic)
    client.messages = MagicMock()
    client.messages.parse = parse or AsyncMock()
    return LLMProvider(api_key="test", client=client, langfuse=langfuse)


def parsed_response(reply: LLMReply):
    return SimpleNamespace(
        parsed_output=reply,
        usage=SimpleNamespace(input_tokens=100, output_tokens=20),
        stop_reason="end_turn",
    )


def api_status_error(status_code: int) -> anthropic.APIStatusError:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx.Response(status_code, request=request, json={"error": {"message": "boom"}})
    return anthropic.APIStatusError("boom", response=response, body=None)


async def test_converse_returns_structured_reply():
    reply = LLMReply(intent="consulta_general", insurer_mention="OSDE", reply_text="¡Hola!")
    provider = make_provider(parse=AsyncMock(return_value=parsed_response(reply)))

    result = await provider.converse("system", [], "hola")

    assert result == reply
    kwargs = provider._client.messages.parse.call_args.kwargs
    assert kwargs["messages"][-1] == {"role": "user", "content": "hola"}
    assert kwargs["output_format"] is LLMReply


async def test_history_precedes_new_message():
    reply = LLMReply(intent="consulta_general", reply_text="ok")
    provider = make_provider(parse=AsyncMock(return_value=parsed_response(reply)))
    history = [
        {"role": "user", "content": "hola"},
        {"role": "assistant", "content": "¡Hola! ¿En qué te ayudo?"},
    ]

    await provider.converse("system", history, "¿atienden sábados?")

    messages = provider._client.messages.parse.call_args.kwargs["messages"]
    assert messages == [*history, {"role": "user", "content": "¿atienden sábados?"}]


async def test_unparsable_output_raises_llm_error():
    provider = make_provider(
        parse=AsyncMock(return_value=SimpleNamespace(parsed_output=None, stop_reason="refusal"))
    )
    with pytest.raises(LLMError) as exc_info:
        await provider.converse("system", [], "hola")
    assert not exc_info.value.retryable


async def test_connection_error_is_retryable():
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    provider = make_provider(
        parse=AsyncMock(side_effect=anthropic.APIConnectionError(request=request))
    )
    with pytest.raises(LLMError) as exc_info:
        await provider.converse("system", [], "hola")
    assert exc_info.value.retryable


async def test_server_error_is_retryable_client_error_is_not():
    provider = make_provider(parse=AsyncMock(side_effect=api_status_error(500)))
    with pytest.raises(LLMError) as exc_info:
        await provider.converse("system", [], "hola")
    assert exc_info.value.retryable

    provider = make_provider(parse=AsyncMock(side_effect=api_status_error(400)))
    with pytest.raises(LLMError) as exc_info:
        await provider.converse("system", [], "hola")
    assert not exc_info.value.retryable


async def test_langfuse_generation_recorded_and_ended(monkeypatch):
    reply = LLMReply(intent="pedir_humano", reply_text="Te contacta una persona.")
    langfuse = MagicMock()
    generation = langfuse.start_observation.return_value
    propagate = MagicMock()
    monkeypatch.setattr("app.providers.llm.propagate_attributes", propagate)
    provider = make_provider(parse=AsyncMock(return_value=parsed_response(reply)), langfuse=langfuse)

    await provider.converse(
        "system", [], "quiero hablar con alguien", conversation_id="abc", tenant_id="galizia"
    )

    # Trace-level attributes: session groups the conversation's turns, the
    # tenant tag is the business dimension.
    propagate_kwargs = propagate.call_args.kwargs
    assert propagate_kwargs["session_id"] == "abc"
    assert propagate_kwargs["tags"] == ["tenant:galizia"]

    start_kwargs = langfuse.start_observation.call_args.kwargs
    assert start_kwargs["as_type"] == "generation"
    assert start_kwargs["name"] == "answer-general-query"
    assert start_kwargs["model_parameters"] == {"max_tokens": 1024}
    assert start_kwargs["metadata"] == {"conversation_id": "abc"}
    update_kwargs = generation.update.call_args.kwargs
    assert update_kwargs["output"] == reply.model_dump()
    assert update_kwargs["usage_details"] == {"input": 100, "output": 20}
    generation.end.assert_called_once()


async def test_langfuse_generation_ended_on_failure():
    langfuse = MagicMock()
    generation = langfuse.start_observation.return_value
    provider = make_provider(
        parse=AsyncMock(side_effect=api_status_error(500)), langfuse=langfuse
    )

    with pytest.raises(LLMError):
        await provider.converse("system", [], "hola")

    assert generation.update.call_args.kwargs["level"] == "ERROR"
    generation.end.assert_called_once()


def test_mask_sensitive_redacts_phones_recursively():
    payload = {
        "messages": [{"role": "user", "content": "mi número es 5491130799821, llamame"}],
        "meta": ["+54 11 3079-9821", {"ok": "sin teléfono"}],
        "count": 3,
    }
    masked = mask_sensitive(payload)
    assert masked["messages"][0]["content"] == "mi número es [tel], llamame"
    assert masked["meta"][0] == "[tel]"
    assert masked["meta"][1] == {"ok": "sin teléfono"}
    assert masked["count"] == 3


def test_system_prompt_interpolates_sedes_and_insurers():
    from app.domain.tenant import Sede, Tenant

    tenant = Tenant(
        id="galizia",
        name="Laboratorio Galizia",
        sedes=[
            Sede(
                id="s1",
                name="Sede Centro",
                labwin_base_url="http://x",
                address="Av. Siempreviva 742",
                opening_hours="Lun a Vie 7 a 12",
            )
        ],
    )
    prompt = build_system_prompt(tenant, insurer_names=["OSDE", "Swiss Medical"])
    assert "Laboratorio Galizia" in prompt
    assert "Av. Siempreviva 742" in prompt
    assert "- OSDE" in prompt
    assert "- Swiss Medical" in prompt

    prompt_sin_lista = build_system_prompt(tenant)
    assert "no tenés acceso a la lista" in prompt_sin_lista
