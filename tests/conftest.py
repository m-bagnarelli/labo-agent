"""Test fixtures.

DB tests run against a real Postgres (docker container `labo-agent-pg`, see
README). A dedicated `labo_agent_test` database is recreated per test session
and migrated with the real Alembic migrations — so every DB test also proves
the migrations apply.
"""

import asyncio
import os
import subprocess

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

ADMIN_URL = os.environ.get(
    "TEST_ADMIN_DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/postgres"
)
TEST_DB_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/labo_agent_test"
)


@pytest.fixture(scope="session")
def migrated_db_url() -> str:
    """Drop/recreate the test database and apply Alembic migrations."""

    async def _reset() -> None:
        engine = create_async_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
        async with engine.connect() as conn:
            from sqlalchemy import text

            await conn.execute(text("DROP DATABASE IF EXISTS labo_agent_test WITH (FORCE)"))
            await conn.execute(text("CREATE DATABASE labo_agent_test"))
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
