"""Retry verification for non-idempotent POST /Pacientes writes."""

from datetime import UTC, datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from app.domain.order import OrderExtraction
from app.providers.labwin import LabWinError, LabWinProvider
from app.services.intake import build_pacientes_payload
from mock_labwin.main import MockLabWin, create_app


def test_intake_payload_carries_the_same_document_type_as_retry_lookup():
    extraction = OrderExtraction(
        is_medical_order=True,
        patient_full_name="DOE, JANE",
        document_number="30111222",
    )

    payload = build_pacientes_payload(
        extraction=extraction,
        validated_data={"practices": [{"status": "matched", "abbreviation": "GLU"}]},
        dni="30111222",
        wa_phone="5491112345678",
    )

    assert payload["TipoDoc"] == "0"


async def test_first_attempt_still_posts_without_a_verification_read():
    requests = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"Numero": "733", "Sucursal": "0", "Suc_Numero": "0"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    provider = LabWinProvider("http://labwin.test", client=client)
    try:
        response = await provider.create_order_if_missing(
            {
                "Table": "Pacientes",
                "TipoDoc": "0",
                "HClin": "30111222",
                "Determinaciones": [{"Abrev": "GLU"}],
            },
            "0",
            "30111222",
            verify_first=False,
        )
    finally:
        await client.aclose()

    assert response["Numero"] == "733"
    assert [request.method for request in requests] == ["POST"]


async def test_retry_reuses_only_one_exact_patient_and_determination_match():
    requests = []
    result = {
        "State": "Ok",
        "RecordSetCount": 1,
        "RecordSet": [
            {
                "Numero": "734",
                "TipoDoc": "0",
                "HClin": "30111222",
                "Determinaciones": [{"Abrev": "GLU"}, {"Abrev": "COL"}],
            }
        ],
    }

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=result)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    provider = LabWinProvider("http://labwin.test", client=client)
    try:
        response = await provider.create_order_if_missing(
            {
                "Table": "Pacientes",
                "TipoDoc": "0",
                "HClin": "30111222",
                "Determinaciones": [{"Abrev": "COL"}, {"Abrev": "GLU"}],
            },
            "0",
            "30111222",
            verify_first=True,
        )
    finally:
        await client.aclose()

    assert response == {
        "Numero": "734",
        "Sucursal": "0",
        "Suc_Numero": "0",
        "reused": True,
    }
    assert len(requests) == 1
    assert requests[0].method == "GET"
    assert requests[0].content
    assert b'"TipoDoc":"0"' in requests[0].content
    assert b'"HClin":"30111222"' in requests[0].content


@pytest.mark.parametrize(
    "read_result",
    [
        {
            "State": "Ok",
            "RecordSetCount": 1,
            "RecordSet": [
                {
                    "Numero": "734",
                    "TipoDoc": "0",
                    "HClin": "30111222",
                    "Determinaciones": [{"Abrev": "TSH"}],
                }
            ],
        },
        {"State": "Ok", "RecordSetCount": 0, "RecordSet": []},
        {
            "State": "Ok",
            "RecordSetCount": 2,
            "RecordSet": [
                {
                    "Numero": "734",
                    "TipoDoc": "0",
                    "HClin": "30111222",
                    "Determinaciones": [{"Abrev": "GLU"}],
                },
                {
                    "Numero": "735",
                    "TipoDoc": "0",
                    "HClin": "30111222",
                    "Determinaciones": [{"Abrev": "GLU"}],
                },
            ],
        },
        {"State": "Error", "Message": "read failed"},
        {"RecordSet": []},
        {"State": "Ok", "RecordSet": "not-a-list"},
        {"State": "Ok", "RecordSet": [None]},
    ],
    ids=[
        "different-order",
        "no-candidate",
        "ambiguous-candidates",
        "error-state",
        "missing-state",
        "malformed-recordset",
        "malformed-row",
    ],
)
async def test_retry_never_posts_without_one_proven_exact_candidate(read_result):
    requests = []

    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, json=read_result)
        return httpx.Response(200, json={"Numero": "999"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    provider = LabWinProvider("http://labwin.test", client=client)
    try:
        with pytest.raises(LabWinError):
            await provider.create_order_if_missing(
                {
                    "Table": "Pacientes",
                    "TipoDoc": "0",
                    "HClin": "30111222",
                    "Determinaciones": [{"Abrev": "GLU"}],
                },
                "0",
                "30111222",
                verify_first=True,
            )
    finally:
        await client.aclose()

    assert [request.method for request in requests] == ["GET"]


def test_mock_created_protocol_is_visible_in_the_current_retry_window():
    store = MockLabWin(
        {
            "Pacientes": {"fields": [], "rows": []},
            "Nomen": {
                "fields": [],
                "rows": [{"Abrev": "GLU", "Nombre": "GLUCOSA", "Codigo": "1", "Precio": "1"}],
            },
        }
    )
    app = create_app(store)

    with TestClient(app) as client:
        created = client.post(
            "/Pacientes",
            json={
                "Table": "Pacientes",
                "TipoDoc": "0",
                "HClin": "30111222",
                "Determinaciones": [{"Abrev": "GLU"}],
            },
        )
        assert created.status_code == 200
        numero = created.json()["Numero"]
        today = datetime.now(UTC).strftime("%Y%m%d")
        found = client.request(
            "GET",
            "/",
            json={
                "Table": "Pacientes",
                "TipoDoc": "0",
                "HClin": "30111222",
                "FechaBegin": today,
                "FechaEnd": today,
            },
        )

    assert found.status_code == 200
    body = found.json()
    assert body["State"] == "Ok"
    assert [row["Numero"] for row in body["RecordSet"]] == [numero]
