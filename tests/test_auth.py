"""Login, session gate, «Mi perfil» password change and the login throttle
(ADR 0028, 0085, 0087)."""

from datetime import UTC, datetime

from conftest import ADMIN_TOKEN, PASSWORD, login, make_operator
from sqlalchemy import update

from app.models import Operator


async def test_login_sets_a_session(client_factory, sessionmaker, tenant):
    await make_operator(sessionmaker, tenant, "ana.op")
    client = client_factory()
    assert (await login(client, "ana.op")) == {"ok": True, "must_change_password": False}
    session = (await client.get("/admin/session")).json()
    assert session["username"] == "ana.op"
    assert session["display_name"] == "Ana"
    assert (await client.get("/admin/conversations")).status_code == 200


async def test_wrong_password_and_unknown_user_look_the_same(client_factory, sessionmaker, tenant):
    await make_operator(sessionmaker, tenant, "ana.op")
    client = client_factory()
    wrong = await client.post("/admin/login", json={"username": "ana.op", "password": "nope"})
    unknown = await client.post("/admin/login", json={"username": "nadie", "password": "nope"})
    assert wrong.status_code == unknown.status_code == 403
    assert wrong.json() == unknown.json()


async def test_deactivated_account_cannot_log_in_and_loses_its_session(
    client_factory, sessionmaker, tenant
):
    await make_operator(sessionmaker, tenant, "ana.op")
    client = client_factory()
    await login(client, "ana.op")
    async with sessionmaker() as session, session.begin():
        await session.execute(
            update(Operator)
            .where(Operator.username == "ana.op")
            .values(disabled_at=datetime.now(UTC))
        )
    assert (await client.get("/admin/conversations")).status_code == 403
    again = await client_factory().post(
        "/admin/login", json={"username": "ana.op", "password": PASSWORD}
    )
    assert again.status_code == 403


async def test_temporary_password_closes_the_console_until_changed(
    client_factory, sessionmaker, tenant
):
    await make_operator(sessionmaker, tenant, "ana.op", must_change_password=True)
    client = client_factory()
    assert (await login(client, "ana.op"))["must_change_password"] is True
    blocked = await client.get("/admin/conversations")
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == "password_change_required"
    assert (await client.get("/admin/config/summary")).status_code == 403
    assert (await client.get("/admin/session")).json()["must_change_password"] is True
    changed = await client.post(
        "/admin/profile/password",
        json={"current_password": PASSWORD, "new_password": "una-nueva-clave"},
    )
    assert changed.status_code == 200
    assert (await client.get("/admin/conversations")).status_code == 200


async def test_password_change_keeps_this_session_and_ends_the_others(
    client_factory, sessionmaker, tenant
):
    await make_operator(sessionmaker, tenant, "ana.op")
    here, elsewhere = client_factory(), client_factory()
    await login(here, "ana.op")
    await login(elsewhere, "ana.op")
    changed = await here.post(
        "/admin/profile/password",
        json={"current_password": PASSWORD, "new_password": "una-nueva-clave"},
    )
    assert changed.status_code == 200
    assert (await here.get("/admin/conversations")).status_code == 200
    assert (await elsewhere.get("/admin/conversations")).status_code == 403


async def test_password_change_rules(client_factory, sessionmaker, tenant):
    await make_operator(sessionmaker, tenant, "ana.op")
    client = client_factory()
    await login(client, "ana.op")

    async def change(current: str, new: str) -> str:
        response = await client.post(
            "/admin/profile/password", json={"current_password": current, "new_password": new}
        )
        assert response.status_code == 422
        return response.json()["detail"]

    assert await change("mal", "una-nueva-clave") == "current_password_wrong"
    assert await change(PASSWORD, "corta") == "password_too_short"
    assert await change(PASSWORD, PASSWORD) == "password_unchanged"


async def test_bearer_has_no_profile(client_factory):
    client = client_factory(Authorization=f"Bearer {ADMIN_TOKEN}")
    assert (await client.get("/admin/profile")).status_code == 403


async def test_throttle_per_username_and_ip_resets_on_success(client_factory, sessionmaker, tenant):
    await make_operator(sessionmaker, tenant, "ana.op")
    here = client_factory(**{"X-Real-IP": "10.0.0.1"})

    async def attempt(client, password: str) -> int:
        response = await client.post(
            "/admin/login", json={"username": "ana.op", "password": password}
        )
        return response.status_code

    assert [await attempt(here, "mal") for _ in range(4)] == [403] * 4
    assert await attempt(here, PASSWORD) == 200  # a success resets the count
    assert [await attempt(here, "mal") for _ in range(5)] == [403] * 5
    assert await attempt(here, PASSWORD) == 429  # even the right password
    elsewhere = client_factory(**{"X-Real-IP": "10.0.0.2"})
    assert await attempt(elsewhere, PASSWORD) == 200


async def test_throttle_per_ip_across_usernames(client_factory, sessionmaker, tenant):
    await make_operator(sessionmaker, tenant, "ana.op")
    client = client_factory(**{"X-Real-IP": "10.0.0.3"})
    for i in range(30):
        response = await client.post(
            "/admin/login", json={"username": f"user{i}", "password": "mal"}
        )
        assert response.status_code == 403
    response = await client.post("/admin/login", json={"username": "ana.op", "password": PASSWORD})
    assert response.status_code == 429
    assert response.json()["detail"] == "too_many_attempts"


async def test_throttle_per_username_across_ips(client_factory, sessionmaker, tenant):
    await make_operator(sessionmaker, tenant, "ana.op")
    await make_operator(sessionmaker, tenant, "beto.op")
    for i in range(10):  # one failure per IP: no username+IP or IP cap trips
        spread = client_factory(**{"X-Real-IP": f"10.1.0.{i}"})
        response = await spread.post("/admin/login", json={"username": "ana.op", "password": "mal"})
        assert response.status_code == 403
    fresh = client_factory(**{"X-Real-IP": "10.1.1.1"})
    response = await fresh.post("/admin/login", json={"username": "ana.op", "password": PASSWORD})
    assert response.status_code == 429  # even the right password, from a new IP
    other = await client_factory(**{"X-Real-IP": "10.1.1.2"}).post(
        "/admin/login", json={"username": "beto.op", "password": PASSWORD}
    )
    assert other.status_code == 200  # another account is untouched


async def test_logout_clears_the_session(client_factory, sessionmaker, tenant):
    await make_operator(sessionmaker, tenant, "ana.op")
    client = client_factory()
    await login(client, "ana.op")
    assert (await client.post("/admin/logout")).status_code == 200
    assert (await client.get("/admin/conversations")).status_code in (401, 403)


async def test_queue_page_size_is_bounded(client_factory, sessionmaker, tenant):
    await make_operator(sessionmaker, tenant, "ana.op")
    client = client_factory()
    await login(client, "ana.op")
    assert (await client.get("/admin/conversations?limit=200")).status_code == 200
    assert (await client.get("/admin/conversations?limit=201")).status_code == 422
    assert (await client.get("/admin/conversations?limit=0")).status_code == 422
    assert (await client.get("/admin/conversations?offset=-1")).status_code == 422
