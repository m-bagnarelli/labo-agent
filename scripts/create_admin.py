"""Create the first admin of a laboratory's operator panel.

A new laboratory has nobody to log in: only an admin of the same laboratory
creates accounts, and the break-glass bearer does not (ADR 0067, 0085). This
creates that first admin with a generated temporary password, printed once;
the console asks for a new one on the first login, as with any account made
from «Usuarios». No password goes through the environment or a file.

    python -m scripts.create_admin --tenant dralorenzatti --username dralorenzatti \
        --display-name "Mariano"

Run it where the target database is reachable (locally, or on the service with
`railway ssh`). It refuses a username that exists anywhere in the product.
"""

import argparse
import asyncio

from sqlalchemy import select

from app.admin.operators import USERNAME_PATTERN, temporary_password
from app.config import get_settings
from app.db import create_engine_and_sessionmaker
from app.models import Tenant
from app.repositories.operators import OperatorRepository


async def main(tenant_slug: str, username: str, display_name: str) -> None:
    if not USERNAME_PATTERN.match(username):
        raise SystemExit(f"invalid username {username!r}: 3–64 letters, digits, '.', '-', '_'")
    settings = get_settings()
    engine, sessionmaker = create_engine_and_sessionmaker(settings.database_url)
    try:
        async with sessionmaker() as session, session.begin():
            tenant = (
                await session.execute(select(Tenant).where(Tenant.slug == tenant_slug))
            ).scalar_one_or_none()
            if tenant is None:
                raise SystemExit(f"no tenant {tenant_slug!r}: run scripts.seed_tenants first")
            operators = OperatorRepository(session)
            if await operators.get_by_username(username) is not None:
                raise SystemExit(f"username {username!r} already exists")
            password = temporary_password()
            await operators.create(tenant.id, username, display_name, password, role="admin")
        print(f"admin {username} created on {tenant_slug}")
        print(f"temporary password (shown once): {password}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tenant", required=True, help="tenant slug, e.g. dralorenzatti")
    parser.add_argument("--username", required=True)
    parser.add_argument("--display-name", required=True, help="what the panel shows for them")
    args = parser.parse_args()
    asyncio.run(main(args.tenant, args.username.strip(), args.display_name.strip()))
