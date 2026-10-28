"""Georef: an address never reaches the logs, and any unexpected answer is
`GeorefUnavailable`, never a crash (ADR 0107)."""

import logging

import httpx
import pytest
from structlog.testing import capture_logs

from app.providers.georef import Area, GeorefClient, GeorefUnavailable

QUILMES = Area("Quilmes", "06658", "06", -34.73, -58.27)
BASE = "https://georef.test/api"


def _client(body) -> GeorefClient:
    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    http = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    return GeorefClient(http, base_url=BASE, timeout_seconds=1)


async def test_an_address_is_never_logged(caplog):
    caplog.set_level(logging.INFO, logger="httpx")
    georef = _client({"direcciones": []})

    await georef.addresses("Calle Secreta 1234", QUILMES)

    assert not [r for r in caplog.records if "Secreta" in r.getMessage()]


async def test_other_hosts_are_still_logged(caplog):
    caplog.set_level(logging.INFO, logger="httpx")
    _client({})  # installs the Georef filter
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200)))

    await http.get("https://labwin.test/pacientes")

    assert [r for r in caplog.records if "labwin.test" in r.getMessage()]


@pytest.mark.parametrize("where", [None, [], "x", 3])
async def test_an_unexpected_location_is_unavailable(where):
    georef = _client({"direcciones": [{"nomenclatura": "X 1", "ubicacion": where}]})

    with pytest.raises(GeorefUnavailable):
        await georef.addresses("X 1", QUILMES)


async def test_impossible_coordinates_are_not_a_place():
    georef = _client(
        {
            "direcciones": [
                {"nomenclatura": "LEJOS 1", "ubicacion": {"lat": 120.0, "lon": -58.0}},
                {"nomenclatura": "SIN 1", "ubicacion": {"lat": None, "lon": None}},
                {"nomenclatura": "CERCA 1", "ubicacion": {"lat": -34.7, "lon": -58.2}},
            ]
        }
    )

    found = await georef.addresses("X 1", QUILMES)

    assert [f.normalized for f in found] == ["CERCA 1"]


@pytest.mark.parametrize("body", [[], {"localidades": None}, {"localidades": [{"nombre": 1}]}])
async def test_an_unexpected_area_answer_is_unavailable(body):
    with pytest.raises(GeorefUnavailable):
        await _client(body).areas("Bernal")


@pytest.mark.parametrize("centroid", [None, {"lat": None, "lon": -58.0}, {"lat": 200, "lon": 0}])
async def test_a_locality_without_a_real_centroid_is_unavailable(centroid):
    body = {
        "localidades": [
            {
                "nombre": "Bernal",
                "provincia": {"id": "06"},
                "departamento": {"id": "06658"},
                "centroide": centroid,
            }
        ]
    }

    with capture_logs() as logs, pytest.raises(GeorefUnavailable):
        await _client(body).areas("Bernal")
    assert [e for e in logs if e["event"] == "georef.unreadable"]
