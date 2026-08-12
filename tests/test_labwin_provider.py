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


def make_post_provider(request: AsyncMock, base_url="http://labwin:8078") -> LabWinProvider:
    client = MagicMock(spec=httpx.AsyncClient)
    client.post = request
    return LabWinProvider(base_url=base_url, bearer_token="tok", client=client)


async def test_create_order_posts_pacientes_and_returns_numero():
    request = AsyncMock(return_value=json_response({"Numero": "26127", "Sucursal": "0",
                                                    "Suc_Numero": "0"}))
    provider = make_post_provider(request)

    response = await provider.create_order({"Table": "Pacientes", "HClin": "30123456"})

    assert response["Numero"] == "26127"
    (args, kwargs) = request.call_args
    assert args[0] == "http://labwin:8078/Pacientes"
    assert kwargs["json"]["HClin"] == "30123456"
    assert kwargs["headers"]["Authorization"] == "Bearer tok"


async def test_create_order_rejected_is_not_retryable():
    request = AsyncMock(return_value=json_response({"Message": "bad request"}, 400))
    provider = make_post_provider(request)

    with pytest.raises(LabWinError) as exc_info:
        await provider.create_order({"Table": "Pacientes"})
    assert exc_info.value.retryable is False


async def test_create_order_server_error_is_retryable():
    request = AsyncMock(return_value=json_response({"error": "boom"}, 500))
    provider = make_post_provider(request)

    with pytest.raises(LabWinError) as exc_info:
        await provider.create_order({"Table": "Pacientes"})
    assert exc_info.value.retryable is True


async def test_create_order_missing_numero_is_error():
    request = AsyncMock(return_value=json_response({"State": "Error", "Message": "no"}))
    provider = make_post_provider(request)

    with pytest.raises(LabWinError):
        await provider.create_order({"Table": "Pacientes"})


async def test_find_latest_order_returns_most_recent_numero_in_window():
    request = AsyncMock(return_value=json_response({
        "State": "Ok", "RecordSetCount": 2,
        "RecordSet": [{"Numero": "26127"}, {"Numero": "26130"}],
    }))
    provider = make_provider(request)

    assert await provider.find_latest_order("0", "30123456") == "26130"
    (args, kwargs) = request.call_args
    body = kwargs["json"]
    assert body["TipoDoc"] == "0" and body["HClin"] == "30123456"
    assert "FechaBegin" in body and "FechaEnd" in body  # bounded window


async def test_find_latest_order_empty_is_none():
    request = AsyncMock(return_value=json_response(ok_envelope(0)))
    provider = make_provider(request)

    assert await provider.find_latest_order("0", "99999999") is None


async def test_create_order_if_missing_reuses_existing():
    """CLAUDE.md §2.5: before creating, verify existence — a protocol that
    already landed (previous attempt) is reused, never duplicated."""
    get_request = AsyncMock(return_value=json_response({"State": "Ok",
                                                        "RecordSetCount": 1,
                                                        "RecordSet": [{"Numero": "26127"}]}))
    post_request = AsyncMock()
    client = MagicMock(spec=httpx.AsyncClient)
    client.get = get_request
    client.post = post_request
    provider = LabWinProvider(base_url="http://labwin:8078", bearer_token="tok", client=client)

    response = await provider.create_order_if_missing({"Table": "Pacientes"}, "0", "30123456")

    assert response["Numero"] == "26127"
    assert response.get("reused") is True
    post_request.assert_not_awaited()


async def test_create_order_if_missing_creates_when_absent():
    get_request = AsyncMock(return_value=json_response(ok_envelope(0)))
    post_request = AsyncMock(return_value=json_response({"Numero": "26131", "Sucursal": "0"}))
    client = MagicMock(spec=httpx.AsyncClient)
    client.get = get_request
    client.post = post_request
    provider = LabWinProvider(base_url="http://labwin:8078", bearer_token="tok", client=client)

    response = await provider.create_order_if_missing({"Table": "Pacientes"}, "0", "30123456")

    assert response["Numero"] == "26131"
    assert response.get("reused") is None
    post_request.assert_awaited()
