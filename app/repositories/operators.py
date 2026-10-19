"""Operator persistence for the SPA login."""

import uuid

from sqlalchemy import Column, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.admin.passwords import hash_password
from app.models import Base, Operator, Tenant


def _references() -> list[Column]:
    """Every column that points at an operator: what an account leaves behind
    (revisions, synonyms, messages, closes, reports, a taken conversation).
    Read from the models, so a new reference counts without touching this."""
    return [
        fk.parent
        for table in Base.metadata.sorted_tables
        for fk in table.foreign_keys
        if fk.column.table is Operator.__table__
    ]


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

    async def get_by_id(self, operator_id: uuid.UUID) -> Operator | None:
        return await self._session.get(Operator, operator_id)

    async def list_for_tenant(self, tenant_id: uuid.UUID) -> list[Operator]:
        """A laboratory's accounts: active first, then by name."""
        result = await self._session.execute(
            select(Operator)
            .where(Operator.tenant_id == tenant_id)
            .order_by(Operator.disabled_at.is_not(None), func.lower(Operator.display_name))
        )
        return list(result.scalars())

    async def create(
        self,
        tenant_id: uuid.UUID,
        username: str,
        display_name: str,
        temporary_password: str,
        *,
        role: str = "operator",
    ) -> Operator:
        """An account with a temporary password (ADR 0085). The caller checks
        the username is free; the unique index still guards a race."""
        row = Operator(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            username=username,
            display_name=display_name,
            password_hash=hash_password(temporary_password),
            role=role,
            must_change_password=True,
        )
        self._session.add(row)
        await self._session.flush()
        return row

    async def with_history(self, operator_ids: list[uuid.UUID]) -> set[uuid.UUID]:
        """The accounts some row points at: they cannot be deleted, only
        deactivated (ADR 0085)."""
        if not operator_ids:
            return set()
        found: set[uuid.UUID] = set()
        for column in _references():
            rows = await self._session.execute(
                select(column).where(column.in_(operator_ids)).distinct()
            )
            found.update(rows.scalars())
        return found

    async def delete(self, operator: Operator) -> None:
        await self._session.delete(operator)
        await self._session.flush()

    async def lock_active_admins(self, tenant_id: uuid.UUID) -> list[Operator]:
        """A laboratory's active admins, row-locked until commit: serializes
        changes that could leave it without one (two admins demoting each
        other at once)."""
        result = await self._session.execute(
            select(Operator)
            .where(
                Operator.tenant_id == tenant_id,
                Operator.role == "admin",
                Operator.disabled_at.is_(None),
            )
            .with_for_update()
        )
        return list(result.scalars())

    async def set_password(self, operator: Operator, password: str, *, temporary: bool) -> None:
        """Store a new hash. A temporary one (issued by an admin) forces a
        change on the next session; the new fingerprint drops every cookie
        minted over the old hash (ADR 0028/0085)."""
        operator.password_hash = hash_password(password)
        operator.must_change_password = temporary
        await self._session.flush()

    async def upsert_demo(self, tenant: Tenant, username: str, password: str) -> Operator:
        """Idempotent demo operator from env. Re-homes to ``tenant``, refreshes
        the hash so a password rotation on the next seed sticks, and makes it
        an admin (it is the laboratory's first user, ADR 0067). Also the way
        back in for a locked-out admin: the seed re-enables the row and drops
        any forced change (ADR 0085). A display name edited in the panel stays."""
        name = username.strip()
        row = await self.get_by_username(name)
        digest = hash_password(password)
        if row is None:
            row = Operator(
                id=uuid.uuid4(),
                tenant_id=tenant.id,
                username=name,
                display_name=name,
                password_hash=digest,
                role="admin",
            )
            self._session.add(row)
        else:
            row.tenant_id = tenant.id
            row.username = name
            row.password_hash = digest
            row.role = "admin"
            row.must_change_password = False
            row.disabled_at = None
        await self._session.flush()
        return row
