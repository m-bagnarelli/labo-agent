"""«Precios particulares»: every operator of the laboratory reads its list and
only an admin edits it; the bearer and a caller without a session do neither (ADR 0097)."""

from conftest import ADMIN_TOKEN, login, make_operator

BASE = "/admin/config/prices"


async def test_operators_read_the_list_and_only_admins_may_edit(
    client_factory, sessionmaker, tenant
):
    await make_operator(sessionmaker, tenant, "ana.op")
    await make_operator(sessionmaker, tenant, "admin.uno", role="admin")
    operator, admin = client_factory(), client_factory()
    await login(operator, "ana.op")
    await login(admin, "admin.uno")

    read = await operator.get(BASE)
    assert read.status_code == 200
    assert read.json()["can_edit"] is False
    assert (await admin.get(BASE)).json()["can_edit"] is True


async def test_no_session_and_bearer_are_refused(client_factory):
    assert (await client_factory().get(BASE)).status_code in (401, 403)
    bearer = client_factory(Authorization=f"Bearer {ADMIN_TOKEN}")
    assert (await bearer.get(BASE)).status_code == 403


async def test_only_an_admin_edits_a_price(client_factory, sessionmaker, tenant):
    await make_operator(sessionmaker, tenant, "ana.op")
    operator = client_factory()
    await login(operator, "ana.op")
    bearer = client_factory(Authorization=f"Bearer {ADMIN_TOKEN}")
    body = {"amount": 9000, "abrevs": []}

    assert (await operator.put(f"{BASE}/glucemia", json=body)).status_code == 403
    assert (await bearer.put(f"{BASE}/glucemia", json=body)).status_code == 403
