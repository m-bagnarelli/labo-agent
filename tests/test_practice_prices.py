"""«Precios particulares»: every operator of the laboratory reads its list;
the break-glass bearer and a caller without a session do not (ADR 0097)."""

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
