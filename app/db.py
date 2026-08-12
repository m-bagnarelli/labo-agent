"""Async SQLAlchemy engine and session factory.

Lazy loading is forbidden project-wide: relationships must be loaded with
explicit selectinload (CLAUDE.md stack rules). Models therefore declare
lazy="raise" by default.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import get_settings


def create_engine_and_sessionmaker(database_url: str | None = None):
    settings = get_settings()
    engine = create_async_engine(database_url or settings.database_url, pool_pre_ping=True)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


@asynccontextmanager
async def session_scope(
    sessionmaker: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """Transactional scope: commit on success, rollback on error."""
    async with sessionmaker() as session:
        async with session.begin():
            yield session
