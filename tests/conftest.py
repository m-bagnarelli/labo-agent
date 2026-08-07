"""Test fixtures.

DB tests run against the Railway *staging* Postgres (public TCP proxy), using
the DATABASE_URL from the environment/.env. A dedicated `labo_agent_test`
database is recreated per test session on that same instance and migrated with
the real Alembic migrations — so every DB test also proves the migrations
apply. The app's own database is never touched beyond CREATE/DROP of the
separate test DB.
"""

import asyncio
import os
import subprocess

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import get_settings

TEST_DB_NAME = "labo_agent_test"


def _replace_db(url: str, dbname: str) -> str:
    base, _, _ = url.rpartition("/")
    return f"{base}/{dbname}"


ADMIN_URL = os.environ.get("TEST_ADMIN_DATABASE_URL") or get_settings().database_url
TEST_DB_URL = _replace_db(ADMIN_URL, TEST_DB_NAME)


@pytest.fixture(scope="session")
def migrated_db_url() -> str:
    """Drop/recreate the test database and apply Alembic migrations."""

    async def _reset() -> None:
        engine = create_async_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
        async with engine.connect() as conn:
            await conn.execute(text(f"DROP DATABASE IF EXISTS {TEST_DB_NAME} WITH (FORCE)"))
            await conn.execute(text(f"CREATE DATABASE {TEST_DB_NAME}"))
        await engine.dispose()

    asyncio.run(_reset())
    subprocess.run(
        [".venv/bin/alembic", "upgrade", "head"],
        check=True,
        env={**os.environ, "DATABASE_URL": TEST_DB_URL},
        capture_output=True,
    )
    return TEST_DB_URL


@pytest.fixture
async def db_engine(migrated_db_url):
    engine = create_async_engine(migrated_db_url)
    yield engine
    await engine.dispose()


@pytest.fixture
async def db_sessionmaker(db_engine):
    from sqlalchemy.ext.asyncio import async_sessionmaker

    return async_sessionmaker(db_engine, expire_on_commit=False)
