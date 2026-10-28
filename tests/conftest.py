"""Permission tests against a real Postgres (ADR 0088).

The database is ``TEST_DATABASE_URL`` (default: ``labo_agent_test`` on the
docker compose Postgres). It is created if missing, migrated with Alembic once
per run, and emptied before every test. Anything that is not a local database
whose name contains ``test`` is refused: these tests TRUNCATE every table.

The app runs without its lifespan: no outbox worker, no WhatsApp, no model,
no LabWin. Tests wire ``app.state`` with what the admin endpoints read.
"""

import os
import subprocess
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import asyncpg
import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.admin.passwords import hash_password
from app.config import Settings
from app.main import create_app
from app.models import Operator, Tenant
from app.providers.georef import Area, GeorefUnavailable, Located

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_URL = "postgresql://postgres:postgres@localhost:5432/labo_agent_test"
ADMIN_TOKEN = "test-admin-token"
PASSWORD = "password-de-prueba"


def _url() -> str:
    url = os.environ.get("TEST_DATABASE_URL", DEFAULT_URL)
    parts = urlsplit(url.replace("+asyncpg", ""))
    if parts.hostname not in ("localhost", "127.0.0.1") or "test" not in parts.path:
        raise RuntimeError(f"refusing to run tests against {parts.hostname}{parts.path}")
    return url.replace("+asyncpg", "")


def _asyncpg_url(url: str) -> str:
    return url.replace("postgresql://", "postgresql+asyncpg://", 1)


async def _ensure_database(url: str) -> None:
    parts = urlsplit(url)
    name = parts.path.lstrip("/")
    admin = await asyncpg.connect(url.replace(parts.path, "/postgres"))
    try:
        exists = await admin.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", name)
        if not exists:
            await admin.execute(f'CREATE DATABASE "{name}"')
    finally:
        await admin.close()


@pytest.fixture(scope="session")
def database_url() -> str:
    import asyncio

    url = _url()
    asyncio.run(_ensure_database(url))
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT,
        env={**os.environ, "DATABASE_URL": url},
        check=True,
        capture_output=True,
    )
    return url


@pytest.fixture
async def sessionmaker(database_url):
    engine = create_async_engine(_asyncpg_url(database_url))
    async with engine.begin() as conn:
        tables = (
            await conn.execute(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                    "AND tablename <> 'alembic_version'"
                )
            )
        ).scalars()
        await conn.execute(text(f"TRUNCATE {', '.join(tables)} RESTART IDENTITY CASCADE"))
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


class FakeTables:
    """The Nomen the practice picker reads; empty is enough to reach the gates."""

    @dataclass
    class _Snapshot:
        nomen: list

    async def get(self, tenant_slug: str):
        return self._Snapshot(nomen=[])

    def invalidate(self, tenant_slug: str) -> None:
        pass


class FakeGeoref:
    """Georef for the console tests: never the real API. Knows one locality;
    `down` makes every call fail like a timeout."""

    down = False

    async def areas(self, locality: str, near=None):
        if self.down:
            raise GeorefUnavailable("areas")
        if locality.lower() != "quilmes oeste":
            return []
        return [Area("Quilmes Oeste", "06658", "06", -34.746, -58.299)]

    async def addresses(self, address: str, area: Area):
        if self.down:
            raise GeorefUnavailable("direcciones")
        return [Located("AV CALCHAQUI 4666, Quilmes, Buenos Aires", -34.7666, -58.2734)]


@pytest.fixture
def app(database_url, sessionmaker):
    settings = Settings(
        database_url=database_url,
        admin_api_token=ADMIN_TOKEN,
        environment="test",
        _env_file=None,
    )
    application = create_app(settings)
    application.state.settings = settings
    application.state.sessionmaker = sessionmaker
    application.state.tenants = {}
    application.state.tables = FakeTables()
    application.state.georef = FakeGeoref()
    return application


@pytest.fixture
def client_factory(app):
    """A fresh HTTP client (own cookie jar) per call: one per person."""
    clients: list[httpx.AsyncClient] = []

    def make(**headers) -> httpx.AsyncClient:
        client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://test", headers=headers
        )
        clients.append(client)
        return client

    yield make
    for client in clients:
        # ASGITransport holds no sockets; dropping the cookies is enough.
        client.cookies.clear()


@pytest.fixture
async def tenant(sessionmaker) -> Tenant:
    return await make_tenant(sessionmaker, "labdemo")


async def make_tenant(sessionmaker, slug: str) -> Tenant:
    async with sessionmaker() as session, session.begin():
        row = Tenant(id=uuid.uuid4(), slug=slug, name=slug.upper())
        session.add(row)
    return row


async def make_operator(
    sessionmaker,
    tenant: Tenant,
    username: str,
    *,
    role: str = "operator",
    must_change_password: bool = False,
) -> Operator:
    async with sessionmaker() as session, session.begin():
        row = Operator(
            id=uuid.uuid4(),
            tenant_id=tenant.id,
            username=username,
            display_name=username.split(".")[0].capitalize(),
            password_hash=hash_password(PASSWORD),
            role=role,
            must_change_password=must_change_password,
        )
        session.add(row)
    return row


async def login(client: httpx.AsyncClient, username: str, password: str = PASSWORD):
    response = await client.post("/admin/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return response.json()
