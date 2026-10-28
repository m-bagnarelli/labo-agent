"""«Agendas»: every operator of the laboratory reads them and only an admin
edits them; the bearer, a caller without a session and another laboratory do
neither. Georef answers locate only for an admin; a renamed insurer stays
exempt from home-visit charges (ADR 0107)."""

from types import SimpleNamespace

from conftest import ADMIN_TOKEN, login, make_operator, make_tenant

from app.providers.knowledge import CoverageEntry
from app.repositories.coverage import CoverageRepository

BASE = "/admin/config/agendas"

HOME_VISIT = {
    "name": "Extracciones a domicilio",
    "kind": "home_visit",
    "active": True,
    "slot_minutes": 300,
    "notice_days": 1,
    "window_days": 21,
    "hours": [{"weekday": d, "first": "07:00", "last": "07:00", "places": None} for d in range(6)],
    "patient_text": "Domicilios de lunes a sábados de 7 a 12.",
    "home_visit": {
        "origin": None,
        "bands": [{"up_to_km": 4, "amount": 5000}, {"up_to_km": 25, "amount": 64800}],
        "exempt_insurers": ["unidad coronaria (metodo)"],
    },
}


async def _clients(client_factory, sessionmaker, tenant):
    await make_operator(sessionmaker, tenant, "ana.op")
    await make_operator(sessionmaker, tenant, "admin.uno", role="admin")
    operator, admin = client_factory(), client_factory()
    await login(operator, "ana.op")
    await login(admin, "admin.uno")
    return operator, admin


async def test_operators_read_and_only_admins_edit(client_factory, sessionmaker, tenant):
    operator, admin = await _clients(client_factory, sessionmaker, tenant)

    assert (await operator.post(BASE, json=HOME_VISIT)).status_code == 403
    created = await admin.post(BASE, json=HOME_VISIT)
    assert created.status_code == 201, created.text
    agenda = created.json()
    # The insurer is not in this laboratory's coverage list: flagged, not hidden.
    assert agenda["home_visit"]["exempt_insurers"] == [
        {"key": "unidad coronaria (metodo)", "name": None}
    ]

    read = await operator.get(BASE)
    assert read.status_code == 200
    assert read.json()["can_edit"] is False
    assert [a["name"] for a in read.json()["agendas"]] == ["Extracciones a domicilio"]
    assert (await admin.get(BASE)).json()["can_edit"] is True

    url = f"{BASE}/{agenda['id']}"
    assert (await operator.put(url, json={**HOME_VISIT, "active": False})).status_code == 403
    assert (await operator.delete(url)).status_code == 403
    updated = await admin.put(url, json={**HOME_VISIT, "notice_days": 2})
    assert updated.status_code == 200
    assert updated.json()["notice_days"] == 2
    assert (await admin.delete(url)).status_code == 204
    assert (await admin.get(BASE)).json()["agendas"] == []


async def test_no_session_and_bearer_are_refused(client_factory):
    assert (await client_factory().get(BASE)).status_code in (401, 403)
    bearer = client_factory(Authorization=f"Bearer {ADMIN_TOKEN}")
    assert (await bearer.get(BASE)).status_code == 403
    assert (await bearer.post(BASE, json=HOME_VISIT)).status_code == 403


async def test_another_laboratory_neither_sees_nor_edits(client_factory, sessionmaker, tenant):
    _, admin = await _clients(client_factory, sessionmaker, tenant)
    agenda = (await admin.post(BASE, json=HOME_VISIT)).json()
    other = await make_tenant(sessionmaker, "otrolab")
    await make_operator(sessionmaker, other, "admin.otro", role="admin")
    stranger = client_factory()
    await login(stranger, "admin.otro")

    assert (await stranger.get(BASE)).json()["agendas"] == []
    url = f"{BASE}/{agenda['id']}"
    assert (await stranger.put(url, json=HOME_VISIT)).status_code == 404
    assert (await stranger.delete(url)).status_code == 404


async def test_one_active_home_visit_agenda_per_laboratory(client_factory, sessionmaker, tenant):
    _, admin = await _clients(client_factory, sessionmaker, tenant)
    assert (await admin.post(BASE, json=HOME_VISIT)).status_code == 201

    second = {**HOME_VISIT, "name": "Domicilios zona sur"}
    refused = await admin.post(BASE, json=second)
    assert refused.status_code == 409
    assert refused.json()["detail"] == {"code": "active_home_visit_exists"}
    assert (await admin.post(BASE, json={**second, "active": False})).status_code == 201
    duplicate = await admin.post(BASE, json={**HOME_VISIT, "active": False})
    assert duplicate.json()["detail"] == {"code": "duplicate_name"}


async def test_only_an_admin_locates_an_address(app, client_factory, sessionmaker, tenant):
    operator, admin = await _clients(client_factory, sessionmaker, tenant)
    body = {"address": "Av. Calchaquí 4666", "locality": "Quilmes Oeste"}

    assert (await operator.post(f"{BASE}/locate", json=body)).status_code == 403
    located = await admin.post(f"{BASE}/locate", json=body)
    assert located.status_code == 200
    assert located.json()["candidates"][0]["normalized"].startswith("AV CALCHAQUI 4666")
    assert located.json()["area"]["exact"] is False
    unknown = await admin.post(f"{BASE}/locate", json={**body, "locality": "Narnia"})
    assert unknown.json() == {"candidates": [], "area": None}

    app.state.georef.down = True
    down = await admin.post(f"{BASE}/locate", json=body)
    assert down.status_code == 503
    assert down.json()["detail"] == {"code": "georef_unavailable"}


async def test_a_renamed_insurer_stays_exempt(app, client_factory, sessionmaker, tenant):
    class Tables:
        async def get(self, tenant_slug: str):
            return SimpleNamespace(nomen=[], obrasoc=[])

        def invalidate(self, tenant_slug: str) -> None:
            pass

    app.state.tables = Tables()
    async with sessionmaker() as session, session.begin():
        revision = await CoverageRepository(session).save(
            tenant.id, [CoverageEntry(name="Unidad Coronaria (Método)")], source="import"
        )
    _, admin = await _clients(client_factory, sessionmaker, tenant)
    await admin.post(BASE, json=HOME_VISIT)
    entry = {"name": "UNIDAD CORONARIA METODO", "acronym": ""}
    url = "/admin/config/coverage/entries/unidad coronaria (metodo)"
    body = {"base_revision": revision.id, "entry": entry}

    preview = await admin.put(f"{url}?dry_run=true", json=body)
    assert preview.status_code == 200, preview.text
    exempt = (await admin.get(BASE)).json()["agendas"][0]["home_visit"]["exempt_insurers"]
    assert exempt == [{"key": "unidad coronaria (metodo)", "name": "Unidad Coronaria (Método)"}]

    assert (await admin.put(url, json=body)).status_code == 200
    exempt = (await admin.get(BASE)).json()["agendas"][0]["home_visit"]["exempt_insurers"]
    assert exempt == [{"key": "unidad coronaria metodo", "name": "UNIDAD CORONARIA METODO"}]


async def test_a_notice_longer_than_the_window_is_refused(client_factory, sessionmaker, tenant):
    _, admin = await _clients(client_factory, sessionmaker, tenant)

    refused = await admin.post(BASE, json={**HOME_VISIT, "notice_days": 30, "window_days": 7})

    assert refused.status_code == 422


async def test_a_home_visit_belongs_to_one_of_the_sedes(app, client_factory, sessionmaker, tenant):
    from app.domain.tenant import Sede
    from app.domain.tenant import Tenant as TenantConfig

    app.state.tenants = {
        "labdemo": TenantConfig(
            id="labdemo",
            name="LAB DEMO",
            sedes=[
                Sede(id="centro", name="Sede Centro", labwin_base_url="http://localhost"),
                Sede(id="norte", name="Sede Norte", labwin_base_url="http://localhost"),
            ],
        )
    }
    _, admin = await _clients(client_factory, sessionmaker, tenant)

    missing = await admin.post(BASE, json=HOME_VISIT)
    assert missing.status_code == 422
    assert missing.json()["detail"] == {"code": "sede_required"}
    unknown = {**HOME_VISIT, "home_visit": {**HOME_VISIT["home_visit"], "sede_id": "sur"}}
    assert (await admin.post(BASE, json=unknown)).json()["detail"] == {"code": "unknown_sede"}
    chosen = {**HOME_VISIT, "home_visit": {**HOME_VISIT["home_visit"], "sede_id": "norte"}}
    created = await admin.post(BASE, json=chosen)
    assert created.status_code == 201
    listed = (await admin.get(BASE)).json()
    assert listed["sedes"] == [
        {"id": "centro", "name": "Sede Centro"},
        {"id": "norte", "name": "Sede Norte"},
    ]
    assert listed["agendas"][0]["home_visit"]["sede_id"] == "norte"


async def test_insurers_that_schedule_the_visit_are_kept_and_follow_renames(
    app, client_factory, sessionmaker, tenant
):
    class Tables:
        async def get(self, tenant_slug: str):
            return SimpleNamespace(nomen=[], obrasoc=[])

        def invalidate(self, tenant_slug: str) -> None:
            pass

    app.state.tables = Tables()
    async with sessionmaker() as session, session.begin():
        revision = await CoverageRepository(session).save(
            tenant.id, [CoverageEntry(name="Unidad Coronaria (Método)")], source="import"
        )
    _, admin = await _clients(client_factory, sessionmaker, tenant)
    text = "Con Método el domicilio lo pedís llamando al 3754-7777."
    body = {
        **HOME_VISIT,
        "home_visit": {
            **HOME_VISIT["home_visit"],
            "insurer_scheduled": [{"key": "unidad coronaria (metodo)", "text": text}],
        },
    }
    created = await admin.post(BASE, json=body)
    assert created.json()["home_visit"]["insurer_scheduled"] == [
        {"key": "unidad coronaria (metodo)", "name": "Unidad Coronaria (Método)", "text": text}
    ]
    twice = {**body, "name": "Otra", "active": False}
    twice["home_visit"] = {
        **body["home_visit"],
        "insurer_scheduled": body["home_visit"]["insurer_scheduled"] * 2,
    }
    assert (await admin.post(BASE, json=twice)).status_code == 422

    url = "/admin/config/coverage/entries/unidad coronaria (metodo)"
    renamed = {"base_revision": revision.id, "entry": {"name": "METODO", "acronym": ""}}
    assert (await admin.put(url, json=renamed)).status_code == 200
    scheduled = (await admin.get(BASE)).json()["agendas"][0]["home_visit"]["insurer_scheduled"]
    assert scheduled == [{"key": "metodo", "name": "METODO", "text": text}]
