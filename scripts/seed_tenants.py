"""Sync the tenant/sede JSON config into the database.

Idempotent: run it after editing tenants.json or after provisioning a new
environment.

    python -m scripts.seed_tenants
"""

import asyncio

from app.config import get_settings
from app.db import create_engine_and_sessionmaker
from app.repositories.tenants import TenantRepository


async def main() -> None:
    settings = get_settings()
    engine, sessionmaker = create_engine_and_sessionmaker(settings.database_url)
    try:
        async with sessionmaker() as session, session.begin():
            repo = TenantRepository(session)
            for tenant_config in settings.load_tenants():
                tenant = await repo.sync_from_config(tenant_config)
                print(f"synced tenant {tenant.slug} ({len(tenant_config.sedes)} sedes)")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
