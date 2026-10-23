"""«Sinónimos»: what a laboratory's admin writes reaches every laboratory that
can hold it, and nothing else (ADR 0079 amendment, 2026-10-21)."""

import uuid
from dataclasses import dataclass

import pytest
from conftest import login, make_operator, make_tenant
from sqlalchemy import select

from app.models import PracticeAlias, PracticeRecord, Tenant

BASE = "/admin/config/practice-aliases"
CATALOG = {"IGA": "INMUNOGLOBULINA A", "GLU": "GLUCEMIA"}


class CatalogTables:
    """Each laboratory's Nomen is its catalog, as outside production."""

    @dataclass
    class _Snapshot:
        nomen: list

    def __init__(self, sessionmaker):
        self._sessionmaker = sessionmaker
        self.invalidated: list[str] = []

    async def get(self, tenant_slug: str):
        async with self._sessionmaker() as session:
            rows = await session.execute(
                select(PracticeRecord.abrev, PracticeRecord.nombre)
                .join(Tenant, Tenant.id == PracticeRecord.tenant_id)
                .where(Tenant.slug == tenant_slug)
            )
        return self._Snapshot(nomen=[{"Abrev": a, "Nombre": n} for a, n in rows.all()])

    def invalidate(self, tenant_slug: str) -> None:
        self.invalidated.append(tenant_slug)


@pytest.fixture
def tables(app, sessionmaker) -> CatalogTables:
    app.state.tables = CatalogTables(sessionmaker)
    return app.state.tables


async def _catalog(sessionmaker, tenant: Tenant, abbrevs, names=CATALOG) -> None:
    async with sessionmaker() as session, session.begin():
        for abrev in abbrevs:
            session.add(
                PracticeRecord(
                    id=uuid.uuid4(),
                    tenant_id=tenant.id,
                    abrev=abrev,
                    nombre=names[abrev],
                    name_key=names[abrev].lower(),
                )
            )


async def _synonyms(sessionmaker) -> dict[str, set[tuple[str, tuple[str, ...]]]]:
    async with sessionmaker() as session:
        rows = await session.execute(
            select(Tenant.slug, PracticeAlias.written, PracticeAlias.practices)
            .join(Tenant, Tenant.id == PracticeAlias.tenant_id)
            .where(PracticeAlias.deleted_at.is_(None))
        )
    found: dict[str, set] = {}
    for slug, written, practices in rows.all():
        found.setdefault(slug, set()).add((written, tuple(p["abrev"] for p in practices)))
    return found


async def _removed(sessionmaker) -> set[tuple[str, str]]:
    async with sessionmaker() as session:
        rows = await session.execute(
            select(Tenant.slug, PracticeAlias.written)
            .join(Tenant, Tenant.id == PracticeAlias.tenant_id)
            .where(PracticeAlias.deleted_at.is_not(None))
        )
    return set(rows.all())


async def _admin(client_factory, sessionmaker, tenant, username):
    await make_operator(sessionmaker, tenant, username, role="admin")
    client = client_factory()
    await login(client, username)
    return client


async def test_a_synonym_added_in_one_laboratory_reaches_the_others(
    client_factory, sessionmaker, tenant, tables
):
    sister = await make_tenant(sessionmaker, "dralorenzatti")
    without_catalog = await make_tenant(sessionmaker, "produccion")
    partial = await make_tenant(sessionmaker, "sinlapractica")
    other_meaning = await make_tenant(sessionmaker, "otrocatalogo")
    await _catalog(sessionmaker, tenant, ["IGA", "GLU"])
    await _catalog(sessionmaker, sister, ["IGA", "GLU"])
    await _catalog(sessionmaker, partial, ["GLU"])
    await _catalog(sessionmaker, other_meaning, ["IGA"], {"IGA": "INSULINA GLUCOSA ANTICUERPOS"})
    admin = await _admin(client_factory, sessionmaker, tenant, "admin.lab")

    response = await admin.post(BASE, json={"written": "Dosaje IgA sérica", "abrevs": ["IGA"]})

    assert response.status_code == 204, response.text
    expected = {("Dosaje IgA sérica", ("IGA",))}
    assert await _synonyms(sessionmaker) == {"labdemo": expected, "dralorenzatti": expected}
    assert sorted(tables.invalidated) == ["dralorenzatti", "labdemo"]
    assert without_catalog.slug not in await _synonyms(sessionmaker)
    assert other_meaning.slug not in await _synonyms(sessionmaker)


async def test_removing_a_synonym_removes_it_everywhere(
    client_factory, sessionmaker, tenant, tables
):
    sister = await make_tenant(sessionmaker, "dralorenzatti")
    await _catalog(sessionmaker, tenant, ["IGA", "GLU"])
    await _catalog(sessionmaker, sister, ["IGA", "GLU"])
    admin = await _admin(client_factory, sessionmaker, tenant, "admin.lab")
    await admin.post(BASE, json={"written": "Glicemia basal", "abrevs": ["GLU"]})
    await admin.post(BASE, json={"written": "Dosaje IgA sérica", "abrevs": ["IGA"]})
    listed = (await admin.get(BASE)).json()["rows"]
    glicemia = next(row["id"] for row in listed if row["written"] == "Glicemia basal")
    tables.invalidated.clear()

    assert (await admin.delete(f"{BASE}/{glicemia}")).status_code == 204

    left = {("Dosaje IgA sérica", ("IGA",))}
    assert await _synonyms(sessionmaker) == {"labdemo": left, "dralorenzatti": left}
    assert sorted(tables.invalidated) == ["dralorenzatti", "labdemo"]
    # Marked removed in both, not deleted: a reload of the file leaves it out (ADR 0098).
    assert await _removed(sessionmaker) == {
        ("labdemo", "Glicemia basal"),
        ("dralorenzatti", "Glicemia basal"),
    }


async def test_adding_a_removed_synonym_again_brings_it_back_everywhere(
    client_factory, sessionmaker, tenant, tables
):
    sister = await make_tenant(sessionmaker, "dralorenzatti")
    await _catalog(sessionmaker, tenant, ["IGA", "GLU"])
    await _catalog(sessionmaker, sister, ["IGA", "GLU"])
    admin = await _admin(client_factory, sessionmaker, tenant, "admin.lab")
    await admin.post(BASE, json={"written": "Glicemia basal", "abrevs": ["GLU"]})
    glicemia = (await admin.get(BASE)).json()["rows"][0]["id"]
    await admin.delete(f"{BASE}/{glicemia}")

    assert (
        await admin.post(BASE, json={"written": "Glicemia basal", "abrevs": ["GLU"]})
    ).status_code == 204

    back = {("Glicemia basal", ("GLU",))}
    assert await _synonyms(sessionmaker) == {"labdemo": back, "dralorenzatti": back}
    assert await _removed(sessionmaker) == set()
    assert (await admin.delete(f"{BASE}/{glicemia}")).status_code == 204


async def test_another_laboratorys_synonym_is_not_found(
    client_factory, sessionmaker, tenant, tables
):
    sister = await make_tenant(sessionmaker, "dralorenzatti")
    await _catalog(sessionmaker, sister, ["IGA"])
    theirs = await _admin(client_factory, sessionmaker, sister, "admin.sister")
    await theirs.post(BASE, json={"written": "Dosaje IgA sérica", "abrevs": ["IGA"]})
    their_id = (await theirs.get(BASE)).json()["rows"][0]["id"]
    ours = await _admin(client_factory, sessionmaker, tenant, "admin.lab")

    assert (await ours.delete(f"{BASE}/{their_id}")).status_code == 404
    assert await _synonyms(sessionmaker) == {"dralorenzatti": {("Dosaje IgA sérica", ("IGA",))}}


async def test_an_operator_cannot_add_or_remove_synonyms(
    client_factory, sessionmaker, tenant, tables
):
    await _catalog(sessionmaker, tenant, ["IGA"])
    await make_operator(sessionmaker, tenant, "ana.op")
    operator = client_factory()
    await login(operator, "ana.op")

    response = await operator.post(BASE, json={"written": "IgA", "abrevs": ["IGA"]})

    assert response.status_code == 403
    assert (await operator.delete(f"{BASE}/{uuid.uuid4()}")).status_code == 403
    assert await _synonyms(sessionmaker) == {}
