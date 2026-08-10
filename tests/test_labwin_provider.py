"""LabWinProvider tests: the read-only REST client (GET with JSON body),
envelope handling and error mapping. The httpx client is mocked — no network."""

from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from app.providers.labwin import LabWinError, LabWinProvider


def make_provider(request: AsyncMock, base_url="http://labwin:8078") -> LabWinProvider:
    client = MagicMock(spec=httpx.AsyncClient)
    client.get = request
    return LabWinProvider(base_url=base_url, bearer_token="tok", client=client)


def json_response(payload: dict, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=payload)


def ok_envelope(count: int) -> dict:
    return {"State": "Ok", "RecordSetCount": count, "RecordSet": [{}] * count}


async def test_find_patient_queries_by_document_and_reports_existence():
    request = AsyncMock(return_value=json_response(ok_envelope(1)))
    provider = make_provider(request)

    assert await provider.find_patient("0", "12345678") is True

    (args, kwargs) = request.call_args
    assert args[0] == "http://labwin:8078"
    assert kwargs["json"] == {
        "Table": "Pacientes",
        "TipoDoc": "0",
        "HClin": "12345678",
        "FechaBegin": "20000101",
        "FechaEnd": "20991231",
    }
    assert kwargs["headers"]["Authorization"] == "Bearer tok"


async def test_find_patient_empty_recordset_is_false():
    request = AsyncMock(return_value=json_response(ok_envelope(0)))
    provider = make_provider(request)

    assert await provider.find_patient("0", "99999999") is False


async def test_find_patient_unreachable_is_retryable_error():
    request = AsyncMock(side_effect=httpx.ConnectError("unreachable"))
    provider = make_provider(request)

    with pytest.raises(LabWinError) as exc_info:
        await provider.find_patient("0", "12345678")
    assert exc_info.value.retryable is True


async def test_find_patient_server_error_is_retryable():
    request = AsyncMock(return_value=json_response({"error": "boom"}, 500))
    provider = make_provider(request)

    with pytest.raises(LabWinError) as exc_info:
        await provider.find_patient("0", "12345678")
    assert exc_info.value.retryable is True


async def test_find_patient_client_error_is_not_retryable():
    request = AsyncMock(return_value=json_response({"error": "bad"}, 400))
    provider = make_provider(request)

    with pytest.raises(LabWinError) as exc_info:
        await provider.find_patient("0", "12345678")
    assert exc_info.value.retryable is False
