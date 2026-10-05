"""Per-tenant cache of LabWin's reference tables (Nomen, ObraSoc, Medicos).

Tools validate every practice against Nomen and the pre-write gates need all
three; fetching them on every call is latency on each turn. Codes are
identical across sedes (client-confirmed), so one sede's read serves the
tenant.

A failed refresh serves the last good copy (these tables change on the order
of weeks) and logs it. With no copy at all the read raises, and the caller
treats the tables as unavailable — validation is never skipped silently.

Outside production, the changes an admin made to the mock's nomenclator from
the panel (ADR 0069) are applied to Nomen — only while the sede's LabWin
answers as `mock_labwin`, so a real LabWin's nomenclator is never edited by
hand.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable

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
        # (tenant slug, the mock's Nomen) → the Nomen with the panel's changes.
        mock_nomen: Callable[[str, list[dict]], Awaitable[list[dict]]] | None = None,
    ):
        self._tenants = tenants_by_slug
        self._ttl = ttl_seconds
        self._provider_factory = provider_factory
        self._clock = clock
        self._cache: dict[str, tuple[float, GateTables]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._mock_nomen = mock_nomen
        self._mock: dict[str, bool] = {}

    def invalidate(self, tenant_slug: str) -> None:
        """Drop the tenant's copy: the next read fetches again."""
        self._cache.pop(tenant_slug, None)

    async def is_mock(self, tenant_slug: str) -> bool:
        """Whether the panel's nomenclator changes apply to this tenant: they
        are enabled here and its LabWin is `mock_labwin` (checked on every
        refresh; fails closed)."""
        if self._mock_nomen is None:
            return False
        if tenant_slug not in self._mock:
            provider = self._provider(tenant_slug)
            self._mock[tenant_slug] = provider is not None and await provider.is_mock()
        return self._mock[tenant_slug]

    async def mock_base_nomen(self, tenant_slug: str) -> list[dict]:
        """The mock's own Nomen, before the panel's changes, read fresh.
        Raises `TablesUnavailable`."""
        provider = self._provider(tenant_slug)
        if provider is None:
            raise TablesUnavailable(f"tenant {tenant_slug} has no LabWin sede")
        try:
            return await provider.fetch_table("Nomen")
        except LabWinError as exc:
            raise TablesUnavailable(str(exc)) from exc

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

    def _provider(self, tenant_slug: str) -> LabWinProvider | None:
        tenant = self._tenants.get(tenant_slug)
        sede = next((s for s in tenant.sedes if s.labwin_base_url), None) if tenant else None
        if sede is None:
            return None
        return self._provider_factory(sede.labwin_base_url, sede.labwin_bearer_token)

    async def _fetch(self, tenant_slug: str) -> GateTables:
        provider = self._provider(tenant_slug)
        if provider is None:
            raise TablesUnavailable(f"tenant {tenant_slug} has no LabWin sede")
        nomen, obrasoc, medicos = await asyncio.gather(
            provider.fetch_table("Nomen"),
            provider.fetch_table("ObraSoc"),
            provider.fetch_table("Medicos"),
        )
        if self._mock_nomen is not None:
            self._mock[tenant_slug] = await provider.is_mock()
            if self._mock[tenant_slug]:
                nomen = await self._mock_nomen(tenant_slug, nomen)
        tables = GateTables(nomen=nomen, obrasoc=obrasoc, medicos=medicos)
        if not tables.usable():
            raise TablesUnavailable(f"tenant {tenant_slug}: Nomen or ObraSoc came back empty")
        return tables
