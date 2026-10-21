"""Async SQLAlchemy engine and session factory.

Lazy loading is forbidden project-wide: relationships must be loaded with
explicit selectinload (AGENTS.md stack rules). Models therefore declare
lazy="raise" by default.
"""

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import get_settings


def create_engine_and_sessionmaker(database_url: str | None = None):
    settings = get_settings()
    # hide_parameters: a failed statement's error text would otherwise carry
    # its bind values (a patient's message, an order's extraction) into the
    # logs and Sentry (ADR 0092).
    engine = create_async_engine(
        database_url or settings.database_url, pool_pre_ping=True, hide_parameters=True
    )
    return engine, async_sessionmaker(engine, expire_on_commit=False)
