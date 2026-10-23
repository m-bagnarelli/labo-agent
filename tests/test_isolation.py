"""One laboratory never reaches another's rows (ADR 0028): every panel route
that takes an id answers 404 to another laboratory's session and changes
nothing, and every list shows only the caller's laboratory.

Each route is also called by its own laboratory, which must find the row
(anything but 404), so a 404 here always means «not yours», never «not there».
"""

import uuid
from dataclasses import dataclass, field
from datetime import date

import pytest
from conftest import login, make_operator, make_tenant
from sqlalchemy import func, select

from app.domain.conversation import ConversationState
from app.models import (
    AgentReport,
    CaseResolution,
    Conversation,
    CoverageRevision,
    Message,
    Operator,
    Order,
    OutboxItem,
    PracticeAlias,
    PracticePrice,
    PracticeRecord,
    Request,
    Sede,
)
from app.providers.knowledge import CoverageEntry
from app.repositories.coverage import CoverageRepository

DERIVED = ConversationState.DERIVADO_HUMANO.value


class Tables:
    """LabWin's tables as the panel reads them: a Nomen for the practice
    picker; ObraSoc unreachable (the coverage list then skips its check)."""

    @dataclass
    class _Snapshot:
        nomen: list
        obrasoc: list | None = None

    async def get(self, tenant_slug: str):
        return self._Snapshot(nomen=[{"Abrev": "GLU", "Nombre": "GLUCEMIA"}])

    def invalidate(self, tenant_slug: str) -> None:
        pass


class Storage:
    """A bucket holding every object: the owner gets a signed URL."""

    async def exists(self, key: str) -> bool:
        return True

    async def presigned_url(self, key: str, expires_in: int) -> str:
        return f"https://bucket.test/{key}"


@dataclass
class World:
    conversation: uuid.UUID
    message: uuid.UUID
    operator: uuid.UUID
    alias: uuid.UUID
    # Each laboratory's current coverage revision: "owner" (lab 1), "stranger" (lab 2).
    revision: dict[str, int] = field(default_factory=dict)
    clients: dict = field(default_factory=dict)


async def _sede(session, tenant, slug: str) -> Sede:
    row = Sede(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        slug=slug,
        name=slug.capitalize(),
        labwin_base_url="http://mock-labwin.test",
    )
    session.add(row)
    await session.flush()
    return row


async def _case(session, tenant, sede, phone: str, wa_message_id: str) -> tuple[uuid.UUID, ...]:
    """A handed-off conversation with a photo, its order and its request."""
    conversation = Conversation(
        id=uuid.uuid4(), tenant_id=tenant.id, sede_id=sede.id, wa_phone=phone, state=DERIVED
    )
    session.add(conversation)
    await session.flush()
    message = Message(
        id=uuid.uuid4(),
        conversation_id=conversation.id,
        wa_message_id=wa_message_id,
        direction="in",
        type="image",
        media_ref="meta-media-id",
    )
    order = Order(id=uuid.uuid4(), conversation_id=conversation.id, extraction={})
    session.add_all([message, order])
    await session.flush()
    session.add(
        Request(
            id=uuid.uuid4(),
            conversation_id=conversation.id,
            tenant_id=tenant.id,
            status="HUMAN",
            kind="photo",
            order_id=order.id,
        )
    )
    return conversation.id, message.id


@pytest.fixture
async def world(app, client_factory, sessionmaker, tenant) -> World:
    app.state.tables = Tables()
    app.state.storage = Storage()
    other = await make_tenant(sessionmaker, "otrolab")
    async with sessionmaker() as session, session.begin():
        ours, theirs = await _sede(session, tenant, "centro"), await _sede(session, other, "norte")
        conversation, message = await _case(session, tenant, ours, "5490000000001", "wamid.uno")
        await _case(session, other, theirs, "5490000000002", "wamid.dos")
        session.add(
            PracticeRecord(tenant_id=tenant.id, abrev="GLU", nombre="GLUCEMIA", name_key="glucemia")
        )
        alias = PracticeAlias(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            written="Glicemia",
            name_key="glicemia",
            practices=[{"abrev": "GLU", "nombre": "GLUCEMIA"}],
        )
        session.add(alias)
        session.add_all(
            [
                PracticePrice(
                    tenant_id=tenant.id,
                    written="GLUCEMIA",
                    name_key="glucemia",
                    abbreviations=["GLU"],
                    practices_key="GLU",
                    amount=8000,
                    valid_from=date(2026, 3, 7),
                    source="lista.xlsx",
                ),
                # Still to map: listed, never quoted (ADR 0097).
                PracticePrice(
                    tenant_id=tenant.id,
                    written="PTH",
                    name_key="pth",
                    abbreviations=[],
                    amount=19000,
                    valid_from=date(2026, 3, 7),
                    source="lista.xlsx",
                ),
            ]
        )
        coverage = CoverageRepository(session)
        ours_revision = await coverage.save(
            tenant.id, [CoverageEntry(name="OSDE")], source="upload"
        )
        theirs_revision = await coverage.save(
            other.id, [CoverageEntry(name="Swiss Medical")], source="upload"
        )
    ana = await make_operator(sessionmaker, tenant, "ana.op")
    await make_operator(sessionmaker, tenant, "admin.uno", role="admin")
    await make_operator(sessionmaker, other, "zoe.op")
    await make_operator(sessionmaker, other, "admin.dos", role="admin")
    clients = {}
    for name, username in [
        ("owner", "admin.uno"),
        ("stranger", "zoe.op"),
        ("stranger_admin", "admin.dos"),
    ]:
        clients[name] = client_factory()
        await login(clients[name], username)
    return World(
        conversation=conversation,
        message=message,
        operator=ana.id,
        alias=alias.id,
        revision={"owner": ours_revision.id, "stranger": theirs_revision.id},
        clients=clients,
    )


async def _footprint(sessionmaker, world: World) -> tuple:
    """Everything a route in this file could change in laboratory 1."""
    async with sessionmaker() as session:
        conversation = await session.get(Conversation, world.conversation)
        operator = await session.get(Operator, world.operator)
        counts = [
            await session.scalar(select(func.count()).select_from(model))
            for model in (
                OutboxItem,
                AgentReport,
                CaseResolution,
                CoverageRevision,
                PracticeRecord,
                PracticeAlias,
                Operator,
            )
        ]
        practice = await session.scalar(select(PracticeRecord.nombre))
        prices = (
            await session.execute(
                select(
                    PracticePrice.name_key, PracticePrice.amount, PracticePrice.practices_key
                ).order_by(PracticePrice.name_key)
            )
        ).all()
    return (
        conversation.state,
        conversation.controlled_by_operator_id,
        operator.display_name,
        operator.password_hash,
        operator.disabled_at,
        practice,
        prices,
        *counts,
    )


def _entry(name: str) -> dict:
    return {"name": name}


# (id, which stranger, request builder, the owner's status). The builder gets
# the world and whose revision to edit from ("owner" | "stranger").
ROUTES = [
    (
        "conversation",
        "stranger",
        lambda w, _: ("GET", f"/admin/conversations/{w.conversation}", None),
        200,
    ),
    (
        "messages",
        "stranger",
        lambda w, _: ("GET", f"/admin/conversations/{w.conversation}/messages", None),
        200,
    ),
    ("media", "stranger", lambda w, _: ("GET", f"/admin/media/{w.message}", None), 200),
    (
        "nomen",
        "stranger",
        lambda w, _: ("GET", f"/admin/conversations/{w.conversation}/nomen?q=glu", None),
        200,
    ),
    (
        "take-control",
        "stranger",
        lambda w, _: ("POST", f"/admin/conversations/{w.conversation}/take-control", {}),
        200,
    ),
    (
        "return-control",
        "stranger",
        lambda w, _: ("POST", f"/admin/conversations/{w.conversation}/return-control", None),
        409,  # not taken: nothing to give back
    ),
    (
        "finalize",
        "stranger",
        lambda w, _: (
            "POST",
            f"/admin/conversations/{w.conversation}/finalize",
            {"outcome": "discarded"},
        ),
        200,
    ),
    (
        "write",
        "stranger",
        lambda w, _: (
            "POST",
            f"/admin/conversations/{w.conversation}/messages",
            {"body": "hola"},
        ),
        409,  # not taken: take it first
    ),
    (
        "report",
        "stranger",
        lambda w, _: ("POST", f"/admin/conversations/{w.conversation}/report", {}),
        200,
    ),
    (
        "practices",
        "stranger",
        lambda w, _: (
            "POST",
            f"/admin/conversations/{w.conversation}/practices",
            {"choices": [], "removed": [], "remember": []},
        ),
        409,  # nothing to resolve in this request
    ),
    (
        "revision",
        "stranger_admin",
        lambda w, _: ("GET", f"/admin/config/coverage/revisions/{w.revision['owner']}", None),
        200,
    ),
    (
        "revision-restore",
        "stranger_admin",
        lambda w, who: (
            "POST",
            f"/admin/config/coverage/revisions/{w.revision['owner']}/restore",
            {"base_revision": w.revision[who]},
        ),
        200,
    ),
    (
        "insurer-update",
        "stranger_admin",
        lambda w, who: (
            "PUT",
            "/admin/config/coverage/entries/osde",
            {"base_revision": w.revision[who], "entry": _entry("OSDE")},
        ),
        200,
    ),
    (
        "insurer-delete",
        "stranger_admin",
        lambda w, who: (
            "DELETE",
            f"/admin/config/coverage/entries/osde?base_revision={w.revision[who]}",
            None,
        ),
        422,  # the lab's only insurer: a list cannot be empty
    ),
    (
        "practice-update",
        "stranger_admin",
        lambda w, _: (
            "PUT",
            "/admin/config/practices/GLU",
            {"abrev": "GLU", "nombre": "GLUCOSA"},
        ),
        200,
    ),
    (
        "practice-delete",
        "stranger_admin",
        lambda w, _: ("DELETE", "/admin/config/practices/GLU", None),
        204,
    ),
    (
        "operator-update",
        "stranger_admin",
        lambda w, _: (
            "PATCH",
            f"/admin/config/operators/{w.operator}",
            {"display_name": "Otra", "disabled": True},
        ),
        200,
    ),
    (
        "operator-reset-password",
        "stranger_admin",
        lambda w, _: ("POST", f"/admin/config/operators/{w.operator}/reset-password", None),
        200,
    ),
    (
        "operator-delete",
        "stranger_admin",
        lambda w, _: ("DELETE", f"/admin/config/operators/{w.operator}", None),
        204,
    ),
    (
        "price-update",
        "stranger_admin",
        lambda w, _: (
            "PUT",
            "/admin/config/prices/glucemia",
            {"amount": 9000, "abrevs": ["GLU"]},
        ),
        200,
    ),
    (
        "alias-delete",
        "stranger_admin",
        lambda w, _: ("DELETE", f"/admin/config/practice-aliases/{w.alias}", None),
        204,
    ),
]


async def _call(client, method: str, url: str, body):
    if body is None:
        return await client.request(method, url)
    return await client.request(method, url, json=body)


@pytest.mark.parametrize(
    ("stranger", "build", "owner_status"),
    [pytest.param(s, b, o, id=i) for i, s, b, o in ROUTES],
)
async def test_other_laboratory_gets_not_found(sessionmaker, world, stranger, build, owner_status):
    before = await _footprint(sessionmaker, world)

    response = await _call(world.clients[stranger], *build(world, "stranger"))

    assert response.status_code == 404, response.text
    assert await _footprint(sessionmaker, world) == before
    owned = await _call(world.clients["owner"], *build(world, "owner"))
    assert owned.status_code == owner_status, owned.text


async def test_lists_show_only_the_callers_laboratory(world):
    async def seen(who: str) -> dict:
        client = world.clients[who]
        coverage = (await client.get("/admin/config/coverage")).json()
        return {
            "queue": {row["id"] for row in (await client.get("/admin/conversations")).json()},
            "sedes": {row["slug"] for row in (await client.get("/admin/sedes")).json()},
            "operators": {
                row["username"]
                for row in (await client.get("/admin/config/operators")).json()["rows"]
            },
            "coverage": {row["name"] for row in coverage["entries"]},
            "revision": coverage["revision"],
            "revisions": {
                row["id"] for row in (await client.get("/admin/config/coverage/revisions")).json()
            },
            "practices": {
                row["abrev"] for row in (await client.get("/admin/config/practices")).json()["rows"]
            },
            "aliases": {
                row["id"]
                for row in (await client.get("/admin/config/practice-aliases")).json()["rows"]
            },
            "prices": {
                row["key"] for row in (await client.get("/admin/config/prices")).json()["rows"]
            },
            "summary": (await client.get("/admin/config/summary")).json(),
        }

    ours, theirs = await seen("owner"), await seen("stranger_admin")

    assert str(world.conversation) in ours["queue"]
    assert str(world.conversation) not in theirs["queue"]
    assert len(theirs["queue"]) == 1  # their own case only
    assert ours["sedes"] == {"centro"}
    assert theirs["sedes"] == {"norte"}
    assert ours["operators"] == {"ana.op", "admin.uno"}
    assert theirs["operators"] == {"zoe.op", "admin.dos"}
    assert ours["coverage"] == {"OSDE"}
    assert theirs["coverage"] == {"Swiss Medical"}
    assert ours["revision"] == world.revision["owner"]
    assert theirs["revision"] == world.revision["stranger"]
    assert ours["revisions"] == {world.revision["owner"]}
    assert theirs["revisions"] == {world.revision["stranger"]}
    assert ours["practices"] == {"GLU"}
    assert theirs["practices"] == set()
    assert ours["aliases"] == {str(world.alias)}
    assert theirs["aliases"] == set()
    assert ours["prices"] == {"glucemia", "pth"}
    assert theirs["prices"] == set()
    assert ours["summary"] == {"coverage": 1, "practices": 1, "aliases": 1, "prices": 2}
    assert theirs["summary"] == {"coverage": 1, "practices": 0, "aliases": 0, "prices": 0}
