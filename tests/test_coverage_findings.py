"""What the coverage panel says about an insurer's LabWin code (ADR 0109).

The conversation never needs the code, but the LabWin TXT holds every order
whose insurer has none, so the panel keeps flagging it: a missing code is
what keeps those orders out of the file.
"""

from conftest import login, make_operator

from app.providers.knowledge import CoverageEntry
from app.repositories.coverage import CoverageRepository
from app.services.coverage_admin import findings, labwin_status

NO_CODE = CoverageEntry(name="APRES")
OBRASOC = [{"Numero": "77", "Nombre": "BRISTOL"}]


def test_a_missing_code_is_flagged_because_the_export_holds_its_orders():
    out = findings([], [NO_CODE], OBRASOC)

    assert [(f.level, f.code, f.name) for f in out] == [("warning", "missing_labwin_code", "APRES")]
    assert "archivo de LabWin" in out[0].message
    assert labwin_status(NO_CODE, OBRASOC) == "missing"


async def test_the_panel_lists_an_insurer_without_code_as_missing(
    app, client_factory, sessionmaker, tenant
):
    app.state.tables = None
    async with sessionmaker() as session, session.begin():
        await CoverageRepository(session).save(
            tenant.id, [NO_CODE, CoverageEntry(name="OSDE", labwin_code="52")], source="import"
        )
    await make_operator(sessionmaker, tenant, "recepcion.lab")
    client = client_factory()
    await login(client, "recepcion.lab")

    entries = (await client.get("/admin/config/coverage")).json()["entries"]

    assert {e["name"]: e["labwin_status"] for e in entries}["APRES"] == "missing"
