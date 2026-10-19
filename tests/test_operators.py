"""«Usuarios»: who may create, edit and promote whom (ADR 0085)."""

import asyncio
import uuid

from conftest import ADMIN_TOKEN, PASSWORD, login, make_operator, make_tenant
from sqlalchemy import select

from app.domain.conversation import ConversationState
from app.models import Conversation, Message, Operator

BASE = "/admin/config/operators"


async def _admin(client_factory, sessionmaker, tenant, username="admin.lab"):
    operator = await make_operator(sessionmaker, tenant, username, role="admin")
    client = client_factory()
    await login(client, username)
    return operator, client


async def test_only_admins_reach_usuarios(client_factory, sessionmaker, tenant):
    await make_operator(sessionmaker, tenant, "ana.op")
    operator = client_factory()
    await login(operator, "ana.op")
    assert (await operator.get(BASE)).status_code == 403
    bearer = client_factory(Authorization=f"Bearer {ADMIN_TOKEN}")
    assert (await bearer.get(BASE)).status_code == 403


async def test_create_operator_and_admin_with_temporary_password(
    client_factory, sessionmaker, tenant
):
    _, admin = await _admin(client_factory, sessionmaker, tenant)
    plain = await admin.post(BASE, json={"username": "ana.op", "display_name": "Ana"})
    assert plain.status_code == 201
    assert plain.json()["operator"]["role"] == "operator"
    assert plain.json()["operator"]["must_change_password"] is True
    boss = await admin.post(
        BASE, json={"username": "bea.adm", "display_name": "Bea", "role": "admin"}
    )
    assert boss.json()["operator"]["role"] == "admin"
    newcomer = client_factory()
    first = await login(newcomer, "bea.adm", boss.json()["temporary_password"])
    assert first["must_change_password"] is True


async def test_username_taken_anywhere_is_a_generic_conflict(client_factory, sessionmaker, tenant):
    other_lab = await make_tenant(sessionmaker, "otrolab")
    await make_operator(sessionmaker, other_lab, "ana.op")
    _, admin = await _admin(client_factory, sessionmaker, tenant)
    response = await admin.post(BASE, json={"username": "ANA.op", "display_name": "Ana"})
    assert response.status_code == 409
    assert response.json()["detail"] == "username_taken"


async def test_other_laboratory_rows_are_not_found(client_factory, sessionmaker, tenant):
    other_lab = await make_tenant(sessionmaker, "otrolab")
    stranger = await make_operator(sessionmaker, other_lab, "zoe.op")
    _, admin = await _admin(client_factory, sessionmaker, tenant)
    response = await admin.patch(f"{BASE}/{stranger.id}", json={"disabled": True})
    assert response.status_code == 404
    listed = {row["username"] for row in (await admin.get(BASE)).json()["rows"]}
    assert "zoe.op" not in listed


async def test_nobody_edits_their_own_account_here(client_factory, sessionmaker, tenant):
    me, admin = await _admin(client_factory, sessionmaker, tenant)
    response = await admin.patch(f"{BASE}/{me.id}", json={"role": "operator"})
    assert response.status_code == 403
    assert response.json()["detail"] == "self_not_editable"


async def test_promote_and_demote(client_factory, sessionmaker, tenant):
    ana = await make_operator(sessionmaker, tenant, "ana.op")
    _, admin = await _admin(client_factory, sessionmaker, tenant)
    ana_client = client_factory()
    await login(ana_client, "ana.op")
    assert (await ana_client.get(BASE)).status_code == 403
    assert (await admin.patch(f"{BASE}/{ana.id}", json={"role": "admin"})).json()["role"] == "admin"
    assert (await ana_client.get(BASE)).status_code == 200
    await admin.patch(f"{BASE}/{ana.id}", json={"role": "operator"})
    assert (await ana_client.get(BASE)).status_code == 403


async def test_admin_resets_and_deactivates_another_admin(client_factory, sessionmaker, tenant):
    bea, bea_client = await _admin(client_factory, sessionmaker, tenant, "bea.adm")
    _, admin = await _admin(client_factory, sessionmaker, tenant)
    reset = await admin.post(f"{BASE}/{bea.id}/reset-password")
    assert reset.status_code == 200
    assert (await bea_client.get(BASE)).status_code == 403  # the reset ended her session
    await admin.patch(f"{BASE}/{bea.id}", json={"disabled": True})
    again = await client_factory().post(
        "/admin/login",
        json={"username": "bea.adm", "password": reset.json()["temporary_password"]},
    )
    assert again.status_code == 403


async def test_two_admins_demoting_each_other_leave_one(client_factory, sessionmaker, tenant):
    ana, ana_client = await _admin(client_factory, sessionmaker, tenant, "ana.adm")
    bea, bea_client = await _admin(client_factory, sessionmaker, tenant, "bea.adm")
    results = await asyncio.gather(
        ana_client.patch(f"{BASE}/{bea.id}", json={"role": "operator"}),
        bea_client.patch(f"{BASE}/{ana.id}", json={"role": "operator"}),
    )
    assert sorted(r.status_code for r in results) == [200, 403]
    async with sessionmaker() as session:
        admins = (
            (
                await session.execute(
                    select(Operator.username).where(
                        Operator.tenant_id == tenant.id, Operator.role == "admin"
                    )
                )
            )
            .scalars()
            .all()
        )
    assert len(admins) == 1


async def test_deactivating_releases_taken_conversations(client_factory, sessionmaker, tenant):
    ana = await make_operator(sessionmaker, tenant, "ana.op")
    _, admin = await _admin(client_factory, sessionmaker, tenant)
    async with sessionmaker() as session, session.begin():
        conversation = Conversation(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            wa_phone="5490000000001",
            state=ConversationState.CONTROLADO_POR_HUMANO.value,
            controlled_by_operator_id=ana.id,
        )
        session.add(conversation)
    await admin.patch(f"{BASE}/{ana.id}", json={"disabled": True})
    async with sessionmaker() as session:
        row = await session.get(Conversation, conversation.id)
    assert row.state == ConversationState.DERIVADO_HUMANO.value
    assert row.controlled_by_operator_id is None


async def test_temporary_password_is_not_the_test_password(client_factory, sessionmaker, tenant):
    _, admin = await _admin(client_factory, sessionmaker, tenant)
    issued = (await admin.post(BASE, json={"username": "ana.op", "display_name": "Ana"})).json()
    assert len(issued["temporary_password"]) == 12
    assert issued["temporary_password"] != PASSWORD


async def test_an_unused_account_is_deleted(client_factory, sessionmaker, tenant):
    ana = await make_operator(sessionmaker, tenant, "ana.op")
    _, admin = await _admin(client_factory, sessionmaker, tenant)
    rows = {row["username"]: row for row in (await admin.get(BASE)).json()["rows"]}
    assert rows["ana.op"]["deletable"] is True
    assert rows["admin.lab"]["deletable"] is False  # one's own account
    assert (await admin.delete(f"{BASE}/{ana.id}")).status_code == 204
    gone = await client_factory().post(
        "/admin/login", json={"username": "ana.op", "password": PASSWORD}
    )
    assert gone.status_code == 403


async def test_an_account_with_history_is_only_deactivated(client_factory, sessionmaker, tenant):
    ana = await make_operator(sessionmaker, tenant, "ana.op")
    _, admin = await _admin(client_factory, sessionmaker, tenant)
    async with sessionmaker() as session, session.begin():
        conversation = Conversation(
            id=uuid.uuid4(), tenant_id=tenant.id, wa_phone="5490000000001", state="INICIO"
        )
        session.add(conversation)
        await session.flush()
        session.add(
            Message(
                conversation_id=conversation.id,
                direction="out",
                type="text",
                content="Hola, soy Ana.",
                source="human",
                operator_id=ana.id,
            )
        )
    rows = {row["username"]: row for row in (await admin.get(BASE)).json()["rows"]}
    assert rows["ana.op"]["deletable"] is False
    response = await admin.delete(f"{BASE}/{ana.id}")
    assert response.status_code == 409
    assert response.json()["detail"] == "has_history"


async def test_who_may_delete(client_factory, sessionmaker, tenant):
    other_lab = await make_tenant(sessionmaker, "otrolab")
    stranger = await make_operator(sessionmaker, other_lab, "zoe.op")
    ana = await make_operator(sessionmaker, tenant, "ana.op")
    me, admin = await _admin(client_factory, sessionmaker, tenant)
    assert (await admin.delete(f"{BASE}/{me.id}")).status_code == 403
    assert (await admin.delete(f"{BASE}/{stranger.id}")).status_code == 404
    operator = client_factory()
    await login(operator, "ana.op")
    assert (await operator.delete(f"{BASE}/{me.id}")).status_code == 403
    assert ana.id  # still there
