"""Tenant and sede persistence.

The JSON config file (see app.config.Settings.load_tenants) is the source of
truth; these rows are its projection into the database so that conversations
and orders can reference them by id.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.tenant import Tenant as TenantConfig
from app.models import Sede, Tenant, WhatsAppNumber


class TenantConfigError(ValueError):
    """The tenants config cannot be synced as written."""


class TenantRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def get_number(self, phone_number_id: str) -> tuple[WhatsAppNumber, Tenant] | None:
        """The number that received a message and the laboratory it belongs
        to now; None for a number we do not serve or one no laboratory holds."""
        result = await self._session.execute(
            select(WhatsAppNumber, Tenant)
            .join(Tenant, Tenant.id == WhatsAppNumber.tenant_id)
            .where(WhatsAppNumber.phone_number_id == phone_number_id)
        )
        row = result.one_or_none()
        return None if row is None else (row[0], row[1])

    async def get_by_slug(self, slug: str) -> Tenant | None:
        result = await self._session.execute(select(Tenant).where(Tenant.slug == slug))
        return result.scalar_one_or_none()

    async def get_sede(self, tenant_slug: str, sede_slug: str) -> Sede | None:
        """The DB sede row for a tenant+slug pair (the audit table references
        `sedes.id`, while the flow carries the config slug in context)."""
        result = await self._session.execute(
            select(Sede).join(Tenant).where(Tenant.slug == tenant_slug, Sede.slug == sede_slug)
        )
        return result.scalar_one_or_none()

    async def sync_from_config(self, config: TenantConfig) -> Tenant:
        """Upsert a tenant and its sedes from the JSON config. Idempotent."""
        tenant = await self.get_by_slug(config.id)
        if tenant is None:
            tenant = Tenant(slug=config.id, name=config.name)
            self._session.add(tenant)
        tenant.name = config.name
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
            # The token is read from the environment, never stored (ADR 0094);
            # writing NULL also scrubs a value an older seed left.
            sede.labwin_bearer_token = None
            sede.address = sede_config.address
            sede.opening_hours = sede_config.opening_hours
        await self._session.flush()
        return tenant

    async def sync_numbers(self, configs: list[TenantConfig]) -> None:
        """Give every configured WhatsApp number to its laboratory (ADR 0089).

        Run after every tenant is synced. A number listed twice is an error.
        A number moved to another laboratory keeps its row; its old
        conversations stay with the old laboratory. A number the config no
        longer lists is detached (``tenant_id`` null), never deleted."""
        owners: dict[str, str] = {}
        for config in configs:
            for number in config.wa_numbers:
                pid = number.phone_number_id.strip()
                if not pid:
                    raise TenantConfigError(
                        f"{config.id}: a WhatsApp number without phone_number_id"
                    )
                if pid in owners:
                    raise TenantConfigError(
                        f"WhatsApp number {pid} is listed by {owners[pid]} and {config.id}"
                    )
                owners[pid] = config.id
        rows = {
            n.phone_number_id: n
            for n in (await self._session.execute(select(WhatsAppNumber))).scalars()
        }
        for config in configs:
            tenant = await self.get_by_slug(config.id)
            for number in config.wa_numbers:
                pid = number.phone_number_id.strip()
                row = rows.get(pid)
                if row is None:
                    row = WhatsAppNumber(phone_number_id=pid)
                    self._session.add(row)
                row.tenant_id = tenant.id
                row.waba_id = number.waba_id.strip() or None
                row.display_phone = number.display_phone.strip() or None
                row.sede_id = None
                if number.sede:
                    sede = await self.get_sede(config.id, number.sede)
                    if sede is None:
                        raise TenantConfigError(
                            f"{config.id}: WhatsApp number {pid} names unknown sede {number.sede!r}"
                        )
                    row.sede_id = sede.id
        for pid, row in rows.items():
            if pid not in owners:
                row.tenant_id = None
                row.sede_id = None
        await self._session.flush()
