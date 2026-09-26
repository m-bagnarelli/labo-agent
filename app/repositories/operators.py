"""Operator persistence for the SPA login."""

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin.passwords import hash_password
from app.models import Operator, Tenant


class OperatorRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def get_by_username(self, username: str) -> Operator | None:
        key = username.strip().casefold()
        if not key:
            return None
        result = await self._session.execute(
            select(Operator).where(func.lower(Operator.username) == key)
        )
        return result.scalar_one_or_none()

    async def upsert_demo(self, tenant: Tenant, username: str, password: str) -> Operator:
        """Idempotent demo operator from env. Re-homes to ``tenant``, refreshes
        the hash so a password rotation on the next seed sticks, and makes it
        an admin (it is the laboratory's first user, ADR 0067)."""
        name = username.strip()
        row = await self.get_by_username(name)
        digest = hash_password(password)
        if row is None:
            row = Operator(
                id=uuid.uuid4(),
                tenant_id=tenant.id,
                username=name,
                password_hash=digest,
                role="admin",
            )
            self._session.add(row)
        else:
            row.tenant_id = tenant.id
            row.username = name
            row.password_hash = digest
            row.role = "admin"
        await self._session.flush()
        return row
