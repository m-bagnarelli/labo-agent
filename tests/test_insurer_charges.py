"""An insurer's per-order charges and its notice to the patient (ADR 0106).

Mariano, 2026-10-27: «este tipo de cosas como APB material descartable [...]
para que el agente tenga contexto y sepa que responder y como calcular otras
cosas (por ejemplo un precio final). Pero es verdad que tambien algunas cosas
son para informarle al usuario.» The biochemist, for APRES: «Se le cobra el APB
($25.000) y el material descartable ($3000).»

Stage 1 stores them per insurer, edited in the panel; an import keeps the
charges and carries the notice."""

from types import SimpleNamespace

import pytest
from conftest import login, make_operator

from app.providers.knowledge import CoverageEntry, OrderCharge, parse_coverage_rows
from app.repositories.coverage import CoverageRepository
from app.services.coverage_admin import field_changes
from app.services.coverage_import import EXPORT_COLUMNS, combine

APRES = CoverageEntry(
    name="APRES",
    order_charges=[
        OrderCharge(concept="APB", amount=25000),
        OrderCharge(concept="material descartable", amount=3000),
    ],
    patient_notice="Concurrir con DNI y credencial.",
)


def test_an_entry_without_them_has_none():
    entry = CoverageEntry(name="OSDE")

    assert entry.order_charges == []
    assert entry.patient_notice == ""
    # A revision saved before stage 1 restores as an entry without them.
    assert CoverageEntry(**{"name": "OSDE", "acronym": "OSDE"}).order_charges == []


def test_an_import_keeps_the_charges_and_carries_the_notice():
    parsed = parse_coverage_rows(
        [["Nombre", "Aviso al paciente"], ["APRES", "Traer la orden firmada."]]
    )
    incoming = parsed.entries
    assert parsed.present_fields == {"name", "patient_notice"}
    assert incoming[0].patient_notice == "Traer la orden firmada."

    merged = combine([APRES], incoming, {"name", "patient_notice"}, "merge")

    assert merged[0].order_charges == APRES.order_charges
    assert merged[0].patient_notice == "Traer la orden firmada."
    assert ("patient_notice", "Aviso al paciente") in EXPORT_COLUMNS
    assert "order_charges" not in dict(EXPORT_COLUMNS)


def test_the_diff_names_both_fields():
    before = [CoverageEntry(name="APRES")]

    changes = {c.field for c in field_changes(before, [APRES])}

    assert changes == {"order_charges", "patient_notice"}


# --- the panel (Postgres) -------------------------------------------------------

BASE = "/admin/config/coverage"


@pytest.fixture(autouse=True)
def tables(app):
    """LabWin's ObraSoc as the coverage routes read it."""

    class Tables:
        async def get(self, tenant_slug: str):
            return SimpleNamespace(nomen=[], obrasoc=[])

        def invalidate(self, tenant_slug: str) -> None:
            pass

    app.state.tables = Tables()


async def _seeded(sessionmaker, tenant, apres: CoverageEntry | None = None) -> int:
    async with sessionmaker() as session, session.begin():
        revision = await CoverageRepository(session).save(
            tenant.id,
            [apres or CoverageEntry(name="APRES"), CoverageEntry(name="OSDE")],
            source="import",
        )
    return revision.id


async def _admin(client_factory, sessionmaker, tenant):
    await make_operator(sessionmaker, tenant, "admin.lab", role="admin")
    client = client_factory()
    await login(client, "admin.lab")
    return client


def _body(revision: int, **fields) -> dict:
    entry = {
        "name": "APRES",
        "acronym": "",
        "conditions_text": "",
        "requires_authorization": False,
        "order_validity_days": None,
        "accepts_photo_order": True,
        "labwin_code": "",
        "mutual_code": "",
        **fields,
    }
    return {"base_revision": revision, "entry": entry}


async def test_an_admin_saves_charges_and_a_notice(client_factory, sessionmaker, tenant):
    revision = await _seeded(sessionmaker, tenant)
    admin = await _admin(client_factory, sessionmaker, tenant)
    charges = [
        {"concept": "APB", "amount": 25000},
        {"concept": "material descartable", "amount": 3000},
    ]

    response = await admin.put(
        f"{BASE}/entries/apres",
        json=_body(revision, order_charges=charges, patient_notice=" Traer DNI. "),
    )

    assert response.status_code == 200, response.text
    listed = {e["name"]: e for e in (await admin.get(BASE)).json()["entries"]}
    assert listed["APRES"]["order_charges"] == charges
    assert listed["APRES"]["patient_notice"] == "Traer DNI."
    assert listed["OSDE"]["order_charges"] == []
    async with sessionmaker() as session:
        entries = await CoverageRepository(session).list_entries(tenant.id)
    assert entries[0].order_charges == [OrderCharge(**c) for c in charges]
    history = (await admin.get(f"{BASE}/revisions")).json()
    latest = (await admin.get(f"{BASE}/revisions/{history[0]['id']}")).json()
    assert latest["entries"][0]["order_charges"] == charges


async def test_an_entry_without_the_new_fields_saves_as_before(
    client_factory, sessionmaker, tenant
):
    """An older panel bundle sends neither field: they stay as they were."""
    revision = await _seeded(sessionmaker, tenant, APRES)
    admin = await _admin(client_factory, sessionmaker, tenant)

    response = await admin.put(f"{BASE}/entries/apres", json=_body(revision, acronym="AP"))

    assert response.status_code == 200, response.text
    listed = {e["name"]: e for e in (await admin.get(BASE)).json()["entries"]}
    assert listed["APRES"]["acronym"] == "AP"
    assert listed["APRES"]["order_charges"] == [c.model_dump() for c in APRES.order_charges]
    assert listed["APRES"]["patient_notice"] == APRES.patient_notice


async def test_an_entry_that_sends_them_empty_clears_them(client_factory, sessionmaker, tenant):
    revision = await _seeded(sessionmaker, tenant, APRES)
    admin = await _admin(client_factory, sessionmaker, tenant)

    response = await admin.put(
        f"{BASE}/entries/apres", json=_body(revision, order_charges=[], patient_notice="")
    )

    assert response.status_code == 200, response.text
    listed = {e["name"]: e for e in (await admin.get(BASE)).json()["entries"]}
    assert listed["APRES"]["order_charges"] == []
    assert listed["APRES"]["patient_notice"] == ""


@pytest.mark.parametrize(
    "charges",
    [
        [{"concept": "APB", "amount": 0}],
        [{"concept": "APB", "amount": -1}],
        [{"concept": "  ", "amount": 1000}],
        [{"concept": "APB", "amount": 1000}] * 11,
    ],
)
async def test_a_charge_needs_a_concept_and_a_positive_amount(
    client_factory, sessionmaker, tenant, charges
):
    revision = await _seeded(sessionmaker, tenant)
    admin = await _admin(client_factory, sessionmaker, tenant)

    response = await admin.put(f"{BASE}/entries/apres", json=_body(revision, order_charges=charges))

    assert response.status_code == 422, response.text


# --- the verifier's findings, 2026-10-27 -----------------------------------------


async def test_an_import_preview_never_asks_for_the_charges_column(
    client_factory, sessionmaker, tenant
):
    """No file has a charges column: the preview must not say it is missing."""
    await _seeded(sessionmaker, tenant)
    admin = await _admin(client_factory, sessionmaker, tenant)
    csv = "Nombre;Sigla;Condiciones de atención;Requiere autorización;Vencimiento de la orden en días;"
    csv += "Acepta la orden por foto;Código LabWin;Código Mutual;Aviso al paciente\nAPRES;;;No;;Sí;;;\n"

    response = await admin.post(f"{BASE}/import/preview?format=csv", content=csv.encode())

    assert response.status_code == 200, response.text
    assert response.json()["file"]["columns_missing"] == []


def test_the_import_script_keeps_what_its_source_does_not_carry():
    from app.services.coverage_import import script_present_fields

    sheet = [CoverageEntry(name="APRES")]
    present = script_present_fields(sheet, None)
    assert "order_charges" not in present
    assert "patient_notice" not in present
    assert combine([APRES], sheet, present, "replace")[0].order_charges == APRES.order_charges
    assert combine([APRES], sheet, present, "replace")[0].patient_notice == APRES.patient_notice

    rows = [{"name": "APRES", "patient_notice": "Nuevo aviso."}]
    present = script_present_fields([CoverageEntry(**r) for r in rows], rows)
    assert present == {"name", "patient_notice"}
    merged = combine([APRES], [CoverageEntry(**r) for r in rows], present, "replace")
    assert merged[0].order_charges == APRES.order_charges
    assert merged[0].patient_notice == "Nuevo aviso."
