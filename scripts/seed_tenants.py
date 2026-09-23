"""Sync the tenant/sede JSON config into the database.

Idempotent: run it after editing tenants.json or after provisioning a new
environment. When ``ADMIN_UI_USERNAME`` and ``ADMIN_UI_PASSWORD`` are set,
also upserts the demo operator onto LAB DEMO (``labdemo``) or the first
tenant — passwords are hashed, never written to the JSON file.

    python -m scripts.seed_tenants
"""

import asyncio

from app.config import get_settings
from app.db import create_engine_and_sessionmaker
from app.repositories.operators import OperatorRepository
from app.repositories.tenants import TenantRepository


async def main() -> None:
    settings = get_settings()
    engine, sessionmaker = create_engine_and_sessionmaker(settings.database_url)
    try:
        async with sessionmaker() as session, session.begin():
            repo = TenantRepository(session)
            demo_tenant = None
            last = None
            for tenant_config in settings.load_tenants():
                tenant = await repo.sync_from_config(tenant_config)
                last = tenant
                if tenant.slug == "labdemo":
                    demo_tenant = tenant
                print(f"synced tenant {tenant.slug} ({len(tenant_config.sedes)} sedes)")
            target = demo_tenant or last
            user = settings.admin_ui_username.strip()
            password = settings.admin_ui_password
            if target is not None and user and password:
                await OperatorRepository(session).upsert_demo(target, user, password)
                print(f"seeded operator {user} on {target.slug}")
            elif not user or not password:
                print("skipped operator seed (ADMIN_UI_USERNAME / ADMIN_UI_PASSWORD empty)")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
