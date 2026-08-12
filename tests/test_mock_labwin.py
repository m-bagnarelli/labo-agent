"""The mock must honour the contract in docs/labwin-api.md.

These tests are the guard against the mock drifting into a laxer or friendlier
API than the real LabWin: code written in F2/F3 against a wrong mock would fail
only in production.
"""

import base64

import pytest
from fastapi.testclient import TestClient

from mock_labwin.main import MockLabWin, create_app, load_data


@pytest.fixture
def client() -> TestClient:
    # A fresh store per test: writes must not leak between tests.
    return TestClient(create_app(MockLabWin(load_data())))


def request_with_body(client: TestClient, path: str, body: dict):
    """The API documents reads as GET carrying a JSON body."""
    return client.request("GET", path, json=body)


def test_envelope_shape_and_all_values_are_strings(client):
    response = request_with_body(
        client, "/", {"Table": "ObraSoc", "Field": "Sigla", "Value": "OSDE"}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["State"] == "Ok"
    assert body["RecordSetCount"] == len(body["RecordSet"]) == 1
    row = body["RecordSet"][0]
    assert row["Nombre"] == "OSDE BINARIO"
    assert all(isinstance(v, str) for v in row.values()), "LabWin returns every value as a string"


def test_table_without_filter_returns_field_structure(client):
    body = request_with_body(client, "/", {"Table": "Medicos"}).json()
    assert body["State"] == "Ok"
    first = body["RecordSet"][0]
    assert set(first) == {"FieldName", "FieldTitle", "FieldType"}
    assert first["FieldName"] == "Numero"


def test_path_form_matches_body_form(client):
    by_path = client.get("/Medicos/Numero/92").json()
    by_body = request_with_body(
        client, "/", {"Table": "Medicos", "Field": "Numero", "Value": "92"}
    ).json()
    assert by_path["RecordSet"] == by_body["RecordSet"]
    assert by_path["RecordSet"][0]["Nombre"] == "PATITUCHI, ROBERTO"


def test_table_names_are_case_insensitive(client):
    assert client.get("/medicos").status_code == 200
    assert client.get("/Medicos").status_code == 200


def test_unknown_table_is_rejected(client):
    assert client.get("/NoExiste").status_code == 404


def test_patient_query_requires_a_date_range(client):
    """The real server demands FechaBegin/FechaEnd to bound its load."""
    response = request_with_body(client, "/Pacientes", {"TipoDoc": "0", "HClin": "12345678"})
    assert response.status_code == 400
    assert "FechaBegin" in response.json()["Message"]


def test_patient_lookup_by_document(client):
    body = request_with_body(
        client,
        "/Pacientes",
        {"TipoDoc": "0", "HClin": "12345678", "FechaBegin": "20260101", "FechaEnd": "20260131"},
    ).json()
    assert body["RecordSetCount"] == 1
    row = body["RecordSet"][0]
    assert row["Nombre"] == "SANCHEZ, ADRIANA"
    assert len(row["Determinaciones"]) == 2
    assert row["Determinaciones"][0]["Resultados"][0]["Valor"] == "150"


def test_date_range_excludes_protocols_outside_the_window(client):
    body = request_with_body(
        client,
        "/Pacientes",
        {"TipoDoc": "0", "HClin": "12345678", "FechaBegin": "20260201", "FechaEnd": "20260228"},
    ).json()
    assert body["RecordSetCount"] == 0


def test_direct_protocol_lookup_needs_no_date_range(client):
    body = request_with_body(client, "/Pacientes", {"Numero": "74351"}).json()
    assert body["RecordSetCount"] == 1
    assert body["RecordSet"][0]["Nombre"] == "GOMEZ, JUAN CARLOS"


def test_fields_projection_with_determination_and_result_prefixes(client):
    body = request_with_body(
        client,
        "/Pacientes",
        {
            "Nclin": "1234",
            "FechaBegin": "20260101",
            "FechaEnd": "20260131",
            "Fields": "Sucursal,Numero,Nombre,D.Abrev,D.Codigo,R.Nombre,R.Valor",
        },
    ).json()
    row = body["RecordSet"][0]
    assert set(row) == {"Sucursal", "Numero", "Nombre", "Determinaciones"}
    determination = row["Determinaciones"][0]
    assert set(determination) == {"Abrev", "Codigo", "Resultados"}
    assert set(determination["Resultados"][0]) == {"Nombre", "Valor"}


def test_completo_filter_separates_finished_protocols(client):
    window = {"FechaBegin": "20260101", "FechaEnd": "20260131"}

    complete = request_with_body(client, "/Pacientes", {**window, "Completo": "1"}).json()
    incomplete = request_with_body(client, "/Pacientes", {**window, "Completo": "0"}).json()
    everything = request_with_body(client, "/Pacientes", window).json()

    complete_numbers = {r["Numero"] for r in complete["RecordSet"]}
    incomplete_numbers = {r["Numero"] for r in incomplete["RecordSet"]}
    # 74351 has a TSH still unvalidated, so it is not complete.
    assert "74351" in incomplete_numbers
    assert "74351" not in complete_numbers
    assert complete_numbers & incomplete_numbers == set()
    assert everything["RecordSetCount"] == complete["RecordSetCount"] + incomplete["RecordSetCount"]


def test_pdf_is_attached_only_for_complete_protocols(client):
    window = {"FechaBegin": "20260101", "FechaEnd": "20260131"}
    body = request_with_body(
        client, "/Pacientes", {**window, "PDFFileName": True, "PDFBase64": True}
    ).json()

    for row in body["RecordSet"]:
        determinations_done = all(
            d["Cargado"] == "1" and d["Validado"] == "1" for d in row["Determinaciones"]
        )
        if determinations_done:
            assert row["PDFFileName"].endswith(f"{row['Numero']}.pdf")
            assert base64.b64decode(row["PDFBase64"]).startswith(b"%PDF")
        else:
            assert "PDFFileName" not in row and "PDFBase64" not in row


def test_novedades_requires_a_window_and_can_force_all(client):
    assert request_with_body(client, "/novedades", {}).status_code == 400

    body = request_with_body(
        client,
        "/novedades",
        {"FechaBegin": "20260101", "FechaEnd": "20260131", "EnviarTodos": True},
    ).json()
    assert body["RecordSetCount"] >= 3


def test_novedades_can_filter_by_last_modified_date(client):
    body = request_with_body(
        client,
        "/novedades",
        {
            "FechaBegin": "20260105",
            "FechaEnd": "20260105",
            "EnviarTodos": True,
            "UseLastModifiedDate": True,
        },
    ).json()
    assert {r["Numero"] for r in body["RecordSet"]} == {"74352"}


def test_generic_write_returns_the_assigned_number(client):
    response = client.post(
        "/",
        json={"Table": "InterChg", "Nombre": "ALTE. BROWN", "NoInformes": "0", "SubeACloud": "1"},
    )
    assert response.status_code == 200
    numero = response.json()["Numero"]
    assert numero.isdigit()

    created = client.get(f"/InterChg/Numero/{numero}").json()
    assert created["RecordSet"][0]["Nombre"] == "ALTE. BROWN"


def test_create_order_answers_documented_keys_and_is_readable_back(client):
    response = client.post(
        "/Pacientes",
        json={
            "Table": "Pacientes",
            "HClin": "69691",
            "TipoDoc": "0",
            "Nombre": "FERNANDEZ, ADALBERTO",
            "Sexo": "1",
            "FNacim": "28-02-1980",
            "Mutual": "12",
            "NumMedico": "92",
            "Carnet": "29159962/00",
            "Determinaciones": [
                {"Abrev": "GLU", "Facturar": "1", "Informar": "1", "TrajoMuestra": "1"},
                {"Abrev": "COL", "Facturar": "1", "Informar": "1", "TrajoMuestra": "1"},
            ],
        },
    )
    assert response.status_code == 200
    created = response.json()
    assert set(created) == {"Numero", "Sucursal", "Suc_Numero"}

    found = request_with_body(client, "/Pacientes", {"Numero": created["Numero"]}).json()
    assert found["RecordSetCount"] == 1
    row = found["RecordSet"][0]
    assert row["Nombre"] == "FERNANDEZ, ADALBERTO"
    abbreviations = [d["Abrev"] for d in row["Determinaciones"]]
    assert abbreviations == ["GLU", "COL"]
    # Practice names are resolved from Nomen, and results start empty.
    assert row["Determinaciones"][0]["Nombre"] == "GLUCEMIA"
    assert row["Determinaciones"][0]["Resultados"] == []
    assert not is_row_complete(row)


def is_row_complete(row: dict) -> bool:
    return all(d["Cargado"] == "1" and d["Validado"] == "1" for d in row["Determinaciones"])


def test_create_order_is_not_idempotent(client):
    """Documents the assumption F3 must respect: never blind-retry a create."""
    payload = {
        "Table": "Pacientes",
        "HClin": "69691",
        "Nombre": "FERNANDEZ, ADALBERTO",
        "Determinaciones": [{"Abrev": "GLU"}],
    }
    first = client.post("/Pacientes", json=payload).json()
    second = client.post("/Pacientes", json=payload).json()
    assert first["Numero"] != second["Numero"], "a repeated POST creates a second order"


def test_bearer_token_is_enforced_when_configured(monkeypatch):
    monkeypatch.setenv("MOCK_LABWIN_BEARER_TOKEN", "ABCD-EFGH")
    guarded = TestClient(create_app(MockLabWin(load_data())))

    assert guarded.get("/Medicos").status_code == 401
    assert guarded.get("/Medicos", headers={"Authorization": "Bearer WRONG"}).status_code == 401
    assert guarded.get("/Medicos", headers={"Authorization": "Bearer ABCD-EFGH"}).status_code == 200


def test_nomen_catalog_covers_the_practices_used_in_tests(client):
    body = client.get("/Nomen").json()
    abbreviations = {r["Abrev"] for r in body["RecordSet"]}
    assert {"GLU", "COL", "HEM", "TSH", "ORI"} <= abbreviations
