"""«Preparaciones» (ADR 0108): the laboratory's preparation texts, each with the
practices it applies to. Every operator reads them; only an admin creates,
edits or deletes; one practice belongs to at most one preparation; the bearer
and a caller without a session do neither. The seed loads a laboratory's first
list only."""

import uuid

from conftest import ADMIN_TOKEN, login, make_operator, make_tenant

from app.models import PracticeRecord, StudyPreparation
from app.services.study_preparation import plan_preparations

BASE = "/admin/config/preparations"
PSA = {"title": "PSA", "body": "Concurrir al laboratorio con 8 horas de ayuno.", "abrevs": ["PSA"]}


async def _catalog(sessionmaker, tenant, *abrevs: str) -> None:
    async with sessionmaker() as session, session.begin():
        session.add_all(
            PracticeRecord(
                tenant_id=tenant.id, abrev=a, nombre=f"PRACTICA {a}", name_key=f"practica {a}"
            )
            for a in abrevs
        )


async def _admin(client_factory, sessionmaker, tenant):
    await make_operator(sessionmaker, tenant, "admin.uno", role="admin")
    admin = client_factory()
    await login(admin, "admin.uno")
    return admin


async def test_operators_read_and_only_admins_may_edit(client_factory, sessionmaker, tenant):
    await _catalog(sessionmaker, tenant, "PSA")
    await make_operator(sessionmaker, tenant, "ana.op")
    operator = client_factory()
    await login(operator, "ana.op")
    admin = await _admin(client_factory, sessionmaker, tenant)

    assert (await admin.post(BASE, json=PSA)).status_code == 201

    read = (await operator.get(BASE)).json()
    assert read["can_edit"] is False
    assert [r["title"] for r in read["rows"]] == ["PSA"]
    assert (await admin.get(BASE)).json()["can_edit"] is True
    row_id = read["rows"][0]["id"]
    assert (await operator.post(BASE, json=PSA)).status_code == 403
    assert (await operator.put(f"{BASE}/{row_id}", json=PSA)).status_code == 403
    assert (await operator.delete(f"{BASE}/{row_id}")).status_code == 403


async def test_no_session_and_bearer_are_refused(client_factory):
    assert (await client_factory().get(BASE)).status_code in (401, 403)
    bearer = client_factory(Authorization=f"Bearer {ADMIN_TOKEN}")
    assert (await bearer.get(BASE)).status_code == 403
    assert (await bearer.post(BASE, json=PSA)).status_code == 403


async def test_an_admin_creates_one_with_catalog_practices(client_factory, sessionmaker, tenant):
    await _catalog(sessionmaker, tenant, "PSA", "PSL")
    admin = await _admin(client_factory, sessionmaker, tenant)
    body = "Concurrir con 8 horas de ayuno.\nDurante 48hs previas, no mantenga relaciones sexuales."

    created = await admin.post(BASE, json={"title": "PSA", "body": body, "abrevs": ["PSA", "PSL"]})

    assert created.status_code == 201, created.text
    row = created.json()
    assert row["body"] == body
    assert row["practices"] == [
        {"abrev": "PSA", "nombre": "PRACTICA PSA"},
        {"abrev": "PSL", "nombre": "PRACTICA PSL"},
    ]
    assert row["status"] == "sent"
    async with sessionmaker() as session:
        stored = await session.get(StudyPreparation, uuid.UUID(row["id"]))
    assert stored.body == body
    assert stored.abbreviations == ["PSA", "PSL"]


async def test_without_practices_it_is_pending(client_factory, sessionmaker, tenant):
    admin = await _admin(client_factory, sessionmaker, tenant)

    created = await admin.post(BASE, json={**PSA, "title": "Coprocultivo", "abrevs": []})

    assert created.status_code == 201
    assert created.json()["status"] == "pending"


async def test_a_practice_not_in_the_catalog_is_refused(client_factory, sessionmaker, tenant):
    admin = await _admin(client_factory, sessionmaker, tenant)

    refused = await admin.post(BASE, json=PSA)

    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "unknown_practice"
    assert (await admin.get(BASE)).json()["rows"] == []


async def test_one_practice_belongs_to_one_preparation(client_factory, sessionmaker, tenant):
    await _catalog(sessionmaker, tenant, "PSA", "VOL")
    admin = await _admin(client_factory, sessionmaker, tenant)
    assert (await admin.post(BASE, json=PSA)).status_code == 201

    refused = await admin.post(
        BASE, json={"title": "Orina de 24 horas", "body": "Recolectar.", "abrevs": ["VOL", "PSA"]}
    )

    assert refused.status_code == 409
    assert refused.json()["detail"] == {"code": "practice_taken", "abrev": "PSA", "title": "PSA"}
    assert [r["title"] for r in (await admin.get(BASE)).json()["rows"]] == ["PSA"]


async def test_two_preparations_cannot_share_a_title(client_factory, sessionmaker, tenant):
    admin = await _admin(client_factory, sessionmaker, tenant)
    assert (await admin.post(BASE, json={**PSA, "abrevs": []})).status_code == 201

    refused = await admin.post(BASE, json={**PSA, "title": " psa ", "abrevs": []})

    assert refused.status_code == 409
    assert refused.json()["detail"]["code"] == "title_taken"


async def test_an_admin_edits_and_deletes_one(client_factory, sessionmaker, tenant):
    await _catalog(sessionmaker, tenant, "PSA", "PSL")
    admin = await _admin(client_factory, sessionmaker, tenant)
    row_id = (await admin.post(BASE, json=PSA)).json()["id"]

    # Keeping its own practices is not a clash with itself.
    edited = await admin.put(
        f"{BASE}/{row_id}", json={"title": "PSA", "body": "Nuevo texto.", "abrevs": ["PSA", "PSL"]}
    )

    assert edited.status_code == 200, edited.text
    assert edited.json()["body"] == "Nuevo texto."
    assert [p["abrev"] for p in edited.json()["practices"]] == ["PSA", "PSL"]

    assert (await admin.delete(f"{BASE}/{row_id}")).status_code == 204
    assert (await admin.get(BASE)).json()["rows"] == []
    assert (await admin.delete(f"{BASE}/{row_id}")).status_code == 404


async def test_another_laboratorys_preparation_is_not_found(client_factory, sessionmaker, tenant):
    other = await make_tenant(sessionmaker, "otro")
    await _catalog(sessionmaker, other, "PSA")
    await make_operator(sessionmaker, other, "admin.otro", role="admin")
    theirs = client_factory()
    await login(theirs, "admin.otro")
    row_id = (await theirs.post(BASE, json=PSA)).json()["id"]
    admin = await _admin(client_factory, sessionmaker, tenant)

    assert (await admin.put(f"{BASE}/{row_id}", json={**PSA, "abrevs": []})).status_code == 404
    assert (await admin.delete(f"{BASE}/{row_id}")).status_code == 404
    assert (await admin.get(BASE)).json()["rows"] == []


def test_the_seed_checks_the_file_against_the_catalog():
    rows = [
        {"title": "PSA", "body": "Ayuno de 8 horas.", "abrevs": ["PSA"]},
        {"title": "Orina de 24 horas", "body": "Recolectar.", "abrevs": ["VOL", "PSA"]},
        {"title": "psa", "body": "Otro.", "abrevs": []},
        {"title": "Urocultivo", "body": "Chorro medio.", "abrevs": ["RDC", "XYZ"]},
        {"title": "Coprocultivo", "body": "Cortado.", "abrevs": []},
    ]

    plan = plan_preparations(rows, {"PSA", "VOL", "RDC"})

    assert plan.problems == [
        "«Orina de 24 horas»: PSA ya está en «PSA»",
        "«psa» y «PSA» son la misma preparación",
        "«Urocultivo»: XYZ no está en el catálogo",
    ]
    assert plan.pending == ["Coprocultivo"]
