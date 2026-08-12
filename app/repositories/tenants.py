"""Tenant and sede persistence.

The JSON config file (see app.config.Settings.load_tenants) is the source of
truth; these rows are its projection into the database so that conversations
and orders can reference them by id.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.tenant import Tenant as TenantConfig
from app.models import Sede, Tenant


class TenantRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def get_by_wa_phone_number_id(self, wa_phone_number_id: str) -> Tenant | None:
        """Which laboratory owns the number that received a message."""
        result = await self._session.execute(
            select(Tenant).where(Tenant.wa_phone_number_id == wa_phone_number_id)
        )
        return result.scalar_one_or_none()

    async def get_by_slug(self, slug: str) -> Tenant | None:
        result = await self._session.execute(select(Tenant).where(Tenant.slug == slug))
        return result.scalar_one_or_none()

    async def get_sede(self, tenant_slug: str, sede_slug: str) -> Sede | None:
        """The DB sede row for a tenant+slug pair (the audit table references
        `sedes.id`, while the flow carries the config slug in context)."""
        result = await self._session.execute(
            select(Sede)
            .join(Tenant)
            .where(Tenant.slug == tenant_slug, Sede.slug == sede_slug)
        )
        return result.scalar_one_or_none()

    async def sync_from_config(self, config: TenantConfig) -> Tenant:
        """Upsert a tenant and its sedes from the JSON config. Idempotent."""
        tenant = await self.get_by_slug(config.id)
        if tenant is None:
            tenant = Tenant(slug=config.id, name=config.name)
            self._session.add(tenant)
        tenant.name = config.name
        tenant.wa_phone_number_id = config.wa_phone_number_id or None
        await self._session.flush()

        existing = {
            s.slug: s
            for s in (
                await self._session.execute(select(Sede).where(Sede.tenant_id == tenant.id))
            ).scalars()
        }
        for sede_config in config.sedes:
            sede = existing.get(sede_config.id)
            if sede is None:
                sede = Sede(tenant_id=tenant.id, slug=sede_config.id, name=sede_config.name)
                self._session.add(sede)
            sede.name = sede_config.name
            sede.labwin_base_url = sede_config.labwin_base_url
            sede.labwin_bearer_token = sede_config.labwin_bearer_token
            sede.address = sede_config.address
            sede.opening_hours = sede_config.opening_hours
        await self._session.flush()
        return tenant
