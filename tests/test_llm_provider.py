"""LLMProvider unit tests: structured parsing, history reshaping (the fix for
the staging whitespace-loop bug — see docs/adr/0006), the unparsable-output
retry, error mapping to LLMError, Langfuse generation lifecycle, and the
masking hook. The Anthropic SDK is mocked — no network, no API key."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import anthropic
import httpx
import pytest

from app.observability import mask_sensitive
from app.prompts.consulta_general import build_system_prompt
from app.providers.llm import LLMError, LLMProvider, LLMReply, _replay_history


def make_provider(create=None, langfuse=None, max_attempts=2) -> LLMProvider:
    client = MagicMock(spec=anthropic.AsyncAnthropic)
    client.messages = MagicMock()
    client.messages.create = create or AsyncMock()
    return LLMProvider(api_key="test", client=client, langfuse=langfuse, max_attempts=max_attempts)


def sdk_response(reply: LLMReply | None, raw_text: str | None = None, stop_reason="end_turn"):
    text = raw_text if raw_text is not None else reply.model_dump_json()
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(input_tokens=100, output_tokens=20),
        stop_reason=stop_reason,
    )


def api_status_error(status_code: int) -> anthropic.APIStatusError:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    response = httpx.Response(status_code, request=request, json={"error": {"message": "boom"}})
    return anthropic.APIStatusError("boom", response=response, body=None)


async def test_converse_returns_structured_reply():
    reply = LLMReply(intent="consulta_general", insurer_mention="OSDE", reply_text="¡Hola!")
    provider = make_provider(create=AsyncMock(return_value=sdk_response(reply)))

    result = await provider.converse("system", [], "hola")

    assert result == reply
    kwargs = provider._client.messages.create.call_args.kwargs
    assert kwargs["messages"][-1] == {"role": "user", "content": "hola"}
    assert kwargs["output_config"]["format"]["schema"]["additionalProperties"] is False


async def test_assistant_history_is_reshaped_to_json_grammar():
    """The staging bug: replaying assistant turns as prose while this turn's
    output is grammar-constrained to JSON made the model loop on whitespace
    until max_tokens (confirmed 1/20 failures against the real conversation;
    0/20 after this fix). Assistant turns must be replayed as JSON matching
    the output schema."""
    reply = LLMReply(intent="consulta_general", reply_text="ok")
    provider = make_provider(create=AsyncMock(return_value=sdk_response(reply)))
    history = [
        {"role": "user", "content": "hola"},
        {"role": "assistant", "content": "¡Hola! ¿En qué te ayudo?"},
    ]

    await provider.converse("system", history, "¿atienden sábados?")

    messages = provider._client.messages.create.call_args.kwargs["messages"]
    assert messages[0] == {"role": "user", "content": "hola"}
    reshaped = json.loads(messages[1]["content"])
    assert reshaped == {
        "intent": "consulta_general",
        "insurer_mention": None,
        "reply_text": "¡Hola! ¿En qué te ayudo?",
    }
    assert messages[2] == {"role": "user", "content": "¿atienden sábados?"}


async def test_long_assistant_history_is_truncated():
    reply = LLMReply(intent="consulta_general", reply_text="ok")
    long_conditions = "X" * 1000
    provider = make_provider(create=AsyncMock(return_value=sdk_response(reply)))

    await provider.converse(
        "system",
        [{"role": "assistant", "content": long_conditions}],
        "hola",
    )

    reshaped = json.loads(
        provider._client.messages.create.call_args.kwargs["messages"][0]["content"]
    )
    assert len(reshaped["reply_text"]) < len(long_conditions)
    assert reshaped["reply_text"].endswith("…")


def test_replay_history_leaves_user_turns_untouched():
    history = [{"role": "user", "content": "hola"}]
    assert _replay_history(history) == history


async def test_unparsable_output_retries_once_then_succeeds():
    reply = LLMReply(intent="consulta_general", reply_text="ok")
    create = AsyncMock(
        side_effect=[
            sdk_response(None, raw_text=" ", stop_reason="max_tokens"),  # degenerate
            sdk_response(reply),
        ]
    )
    provider = make_provider(create=create)

    result = await provider.converse("system", [], "hola")

    assert result == reply
    assert create.call_count == 2


async def test_unparsable_output_exhausts_attempts_raises_llm_error():
    create = AsyncMock(return_value=sdk_response(None, raw_text=" ", stop_reason="max_tokens"))
    provider = make_provider(create=create, max_attempts=2)

    with pytest.raises(LLMError) as exc_info:
        await provider.converse("system", [], "hola")

    assert create.call_count == 2
    assert not exc_info.value.retryable


async def test_connection_error_is_retryable_and_not_retried_internally():
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    create = AsyncMock(side_effect=anthropic.APIConnectionError(request=request))
    provider = make_provider(create=create)

    with pytest.raises(LLMError) as exc_info:
        await provider.converse("system", [], "hola")

    assert exc_info.value.retryable
    assert create.call_count == 1  # the SDK's own retry policy covers this, not ours


async def test_server_error_is_retryable_client_error_is_not():
    provider = make_provider(create=AsyncMock(side_effect=api_status_error(500)))
    with pytest.raises(LLMError) as exc_info:
        await provider.converse("system", [], "hola")
    assert exc_info.value.retryable

    provider = make_provider(create=AsyncMock(side_effect=api_status_error(400)))
    with pytest.raises(LLMError) as exc_info:
        await provider.converse("system", [], "hola")
    assert not exc_info.value.retryable


async def test_langfuse_generation_recorded_and_ended():
    reply = LLMReply(intent="pedir_humano", reply_text="Te contacta una persona.")
    langfuse = MagicMock()
    generation = langfuse.start_observation.return_value
    provider = make_provider(create=AsyncMock(return_value=sdk_response(reply)), langfuse=langfuse)

    await provider.converse(
        "system", [], "quiero hablar con alguien", conversation_id="abc", tenant_id="galizia"
    )

    start_kwargs = langfuse.start_observation.call_args.kwargs
    assert start_kwargs["as_type"] == "generation"
    assert start_kwargs["metadata"] == {"conversation_id": "abc", "attempt": 1}
    update_kwargs = generation.update.call_args.kwargs
    assert update_kwargs["output"] == reply.model_dump()
    assert update_kwargs["usage_details"] == {"input": 100, "output": 20}
    generation.end.assert_called_once()


async def test_langfuse_propagates_session_and_tenant_tag(monkeypatch):
    reply = LLMReply(intent="consulta_general", reply_text="ok")
    langfuse = MagicMock()
    propagate = MagicMock()
    monkeypatch.setattr("app.providers.llm.propagate_attributes", propagate)
    provider = make_provider(create=AsyncMock(return_value=sdk_response(reply)), langfuse=langfuse)

    await provider.converse("system", [], "hola", conversation_id="abc", tenant_id="galizia")

    propagate_kwargs = propagate.call_args.kwargs
    assert propagate_kwargs["session_id"] == "abc"
    assert propagate_kwargs["tags"] == ["tenant:galizia"]


async def test_langfuse_generation_ended_on_failure():
    langfuse = MagicMock()
    generation = langfuse.start_observation.return_value
    provider = make_provider(create=AsyncMock(side_effect=api_status_error(500)), langfuse=langfuse)

    with pytest.raises(LLMError):
        await provider.converse("system", [], "hola")

    assert generation.update.call_args.kwargs["level"] == "ERROR"
    generation.end.assert_called_once()


async def test_langfuse_records_each_retry_attempt():
    reply = LLMReply(intent="consulta_general", reply_text="ok")
    langfuse = MagicMock()
    create = AsyncMock(
        side_effect=[
            sdk_response(None, raw_text=" ", stop_reason="max_tokens"),
            sdk_response(reply),
        ]
    )
    provider = make_provider(create=create, langfuse=langfuse)

    await provider.converse("system", [], "hola")

    assert langfuse.start_observation.call_count == 2
    attempts = [c.kwargs["metadata"]["attempt"] for c in langfuse.start_observation.call_args_list]
    assert attempts == [1, 2]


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


def test_prompt_bans_emojis_and_invites_order_photo():
    from app.domain.tenant import Tenant

    prompt = build_system_prompt(Tenant(id="lab", name="Laboratorio", sedes=[]))
    # Mariano: friendly but not over-the-top — no emojis, sober tone.
    assert "emojis" in prompt and "NO uses emojis" in prompt
    # A patient announcing an order must be invited to upload the photo,
    # and explicitly told *not* to ask for insurer/sede (that comes from the order).
    order_rule = prompt.split("Si el paciente dice que tiene una orden")[1].split("NUNCA inventes")[
        0
    ]
    assert "mandar una foto de la orden" in order_rule
    assert "No le pidas obra social" in order_rule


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
