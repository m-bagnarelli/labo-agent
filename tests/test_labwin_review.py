"""The operator's review of a queued order before the file (ADR 0111):
approve, correct or reject, through the panel's endpoints."""

import pytest
from conftest import make_operator, make_tenant
from test_labwin_export import (
    _config,
    _confirmed,
    _coverage,
    _items,
    _panel,
    _sede,
    parse,
)

from app.domain.labwin_txt import PACIENTES_COLUMNS
from app.models import LabwinExportItem, Order

URL = "/admin/labwin-exports"


@pytest.fixture
async def lab(app, client_factory, sessionmaker, tenant):
    operator, bearer = await _panel(app, client_factory, sessionmaker, tenant)
    app.state.tenants = {"labdemo": _config(require_approval=True)}
    sede = await _sede(sessionmaker, tenant)
    await _coverage(sessionmaker, tenant, OSDE="52", IOMA="", GALENO="60")
    return operator, bearer, sede


async def _decide(client, order_id, action, version=1, **body):
    return await client.post(
        f"{URL}/orders/{order_id}/review", json={"action": action, "version": version, **body}
    )


async def _generate(client, sede):
    return (await client.post(URL, json={"sede_id": str(sede.id)})).json()


async def _patients(app) -> list[dict]:
    [(data, _)] = app.state.storage.objects.values()
    rows = [fields for kind, fields in parse(data).records if kind == "P"]
    return [dict(zip(PACIENTES_COLUMNS, row, strict=False)) for row in rows]


async def test_only_an_approved_order_goes_in_the_file(app, lab, sessionmaker, tenant):
    operator, _, sede = lab
    approved = await _confirmed(sessionmaker, tenant, sede)
    waiting = await _confirmed(sessionmaker, tenant, sede, dni="44555666")
    assert (await _generate(operator, sede))["exported"] == 0

    assert (await _decide(operator, approved, "approve")).json() == {
        "review": "approved",
        "version": 1,
    }

    assert (await _generate(operator, sede))["exported"] == 1
    items = await _items(sessionmaker)
    assert (items[approved].status, items[waiting].status) == ("exported", "pending")
    assert items[approved].reviewed_by == "recepcion.lab"
    assert (await _decide(operator, approved, "reject", note="tarde")).status_code == 409


async def test_a_rejected_order_never_goes_out(app, lab, sessionmaker, tenant):
    operator, _, sede = lab
    order_id = await _confirmed(sessionmaker, tenant, sede)
    assert (await _decide(operator, order_id, "reject")).status_code == 422

    assert (await _decide(operator, order_id, "reject", note="Duplicada")).status_code == 200

    assert (await _decide(operator, order_id, "approve")).status_code == 409
    # Not even if the laboratory stops asking for approval.
    app.state.tenants = {"labdemo": _config()}
    assert (await _generate(operator, sede))["exported"] == 0
    [row] = (await operator.get(URL)).json()["queued"]
    assert (row["review"], row["review_note"]) == ("rejected", "Duplicada")


async def test_a_correction_reaches_the_file_and_needs_approval_again(
    app, lab, sessionmaker, tenant
):
    operator, _, sede = lab
    order_id = await _confirmed(
        sessionmaker, tenant, sede, practices=(("hemograma", "HEM"), ("glucemia", "GLU"))
    )
    [row] = (await operator.get(URL)).json()["queued"]
    extra = next(p for p in row["practices"] if "gluc" in p.lower())
    await _decide(operator, order_id, "approve")

    corrected = await _decide(
        operator,
        order_id,
        "correct",
        corrections={
            "full_name": "PÉREZ,ANA",
            "dni": "22333444",
            "insurer": "GALENO",
            "removed_practices": [extra],
        },
    )

    assert corrected.json() == {"review": "pending", "version": 2}
    assert (await _generate(operator, sede))["exported"] == 0
    # The approval of what was there before does not count.
    assert (await _decide(operator, order_id, "approve", version=1)).status_code == 409
    assert (await _decide(operator, order_id, "approve", version=2)).status_code == 200
    assert (await _generate(operator, sede))["exported"] == 1
    [patient] = await _patients(app)
    assert (patient["Nombre"], patient["HClin"], patient["Mutual"]) == (
        "PÉREZ,ANA",
        "22333444",
        "60",
    )
    [(data, _)] = app.state.storage.objects.values()
    assert [f[2] for kind, f in parse(data).records if kind == "D"] == ["HEM"]
    async with sessionmaker() as session:
        order = await session.get(Order, order_id)
        assert order.extraction["patient_full_name"] == "Pérez, Juana"  # the original stays


async def test_a_held_order_is_approved_only_once_corrected(lab, sessionmaker, tenant):
    operator, _, sede = lab
    order_id = await _confirmed(sessionmaker, tenant, sede, insurer="IOMA")
    assert (await _decide(operator, order_id, "approve")).json()["detail"] == "held"
    unknown = await _decide(operator, order_id, "correct", corrections={"insurer": "NO EXISTE"})
    assert unknown.status_code == 422

    await _decide(operator, order_id, "correct", corrections={"insurer": "OSDE"})

    assert (await _decide(operator, order_id, "approve", version=2)).status_code == 200


async def test_the_review_is_scoped_to_the_laboratory_and_opt_in(
    app, lab, client_factory, sessionmaker, tenant
):
    operator, bearer, sede = lab
    order_id = await _confirmed(sessionmaker, tenant, sede)
    other = await make_tenant(sessionmaker, "otrolab")
    await make_operator(sessionmaker, other, "otra")
    their_sede = await _sede(sessionmaker, other)
    theirs = await _confirmed(sessionmaker, other, their_sede)

    assert (await _decide(operator, theirs, "approve")).status_code == 404
    assert (await _decide(bearer, order_id, "approve")).status_code == 403
    assert (await _decide(client_factory(), order_id, "approve")).status_code in (401, 403)

    app.state.tenants = {"labdemo": _config()}
    assert (await _decide(operator, order_id, "approve")).status_code == 409
    assert (await _generate(operator, sede))["exported"] == 1
    async with sessionmaker() as session:
        assert (await session.get(LabwinExportItem, (await _items(sessionmaker))[theirs].id)).review
