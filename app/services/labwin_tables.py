"""Per-tenant cache of LabWin's reference tables (Nomen, ObraSoc, Medicos).

Tools validate every practice against Nomen and the pre-write gates need all
three; fetching them on every call is latency on each turn. Codes are
identical across sedes (client-confirmed), so one sede's read serves the
tenant.

A failed refresh serves the last good copy (these tables change on the order
of weeks) and logs it. With no copy at all the read raises, and the caller
treats the tables as unavailable — validation is never skipped silently.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable

import structlog

from app.domain.tenant import Tenant as TenantConfig
from app.providers.labwin import LabWinError, LabWinProvider
from app.services.gates import GateTables

log = structlog.get_logger(__name__)


class TablesUnavailable(RuntimeError):
    """No LabWin tables for this tenant: none configured, or none ever read."""


class LabwinTables:
    def __init__(
        self,
        tenants_by_slug: dict[str, TenantConfig],
        *,
        ttl_seconds: float = 600.0,
        provider_factory: Callable[[str, str | None], LabWinProvider] = LabWinProvider,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._tenants = tenants_by_slug
        self._ttl = ttl_seconds
        self._provider_factory = provider_factory
        self._clock = clock
        self._cache: dict[str, tuple[float, GateTables]] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def get(self, tenant_slug: str) -> GateTables:
        """Fresh-enough tables for the tenant. Raises `TablesUnavailable`."""
        cached = self._cache.get(tenant_slug)
        if cached is not None and self._clock() - cached[0] < self._ttl:
            return cached[1]
        lock = self._locks.setdefault(tenant_slug, asyncio.Lock())
        async with lock:
            cached = self._cache.get(tenant_slug)
            if cached is not None and self._clock() - cached[0] < self._ttl:
                return cached[1]
            try:
                tables = await self._fetch(tenant_slug)
            except (LabWinError, TablesUnavailable) as exc:
                if cached is not None:
                    log.warning("labwin_tables.serving_stale", tenant=tenant_slug, error=str(exc))
                    return cached[1]
                raise TablesUnavailable(str(exc)) from exc
            self._cache[tenant_slug] = (self._clock(), tables)
            return tables

    async def _fetch(self, tenant_slug: str) -> GateTables:
        tenant = self._tenants.get(tenant_slug)
        sede = next((s for s in tenant.sedes if s.labwin_base_url), None) if tenant else None
        if sede is None:
            raise TablesUnavailable(f"tenant {tenant_slug} has no LabWin sede")
        provider = self._provider_factory(sede.labwin_base_url, sede.labwin_bearer_token)
        nomen, obrasoc, medicos = await asyncio.gather(
            provider.fetch_table("Nomen"),
            provider.fetch_table("ObraSoc"),
            provider.fetch_table("Medicos"),
        )
        tables = GateTables(nomen=nomen, obrasoc=obrasoc, medicos=medicos)
        if not tables.usable():
            raise TablesUnavailable(f"tenant {tenant_slug}: Nomen or ObraSoc came back empty")
        return tables
