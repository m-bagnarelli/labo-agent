"""Per-tenant cache of LabWin's reference tables (Nomen, ObraSoc, Medicos).

Tools validate every practice against Nomen and the pre-write gates need all
three; fetching them on every call is latency on each turn. Codes are
identical across sedes (client-confirmed), so one sede's read serves the
tenant.

A failed refresh serves the last good copy (these tables change on the order
of weeks) and logs it. With no copy at all the read raises, and the caller
treats the tables as unavailable — validation is never skipped silently.

A laboratory without LabWin's API module (``Tenant.has_labwin_api`` false,
ADR 0100) has no provider to read: its tables come entirely from Postgres —
the imported catalog is the Nomen, the coverage config is the ObraSoc, Medicos
is empty — with no HTTP. The gates (pure functions over these rows) are the
same in both modes; only the source differs.

Outside production, the laboratory's practice catalog (ADR 0071) is the
Nomen — only while the sede's LabWin answers as `mock_labwin` and the catalog
has rows, so a real LabWin's nomenclator is never replaced, and a tenant that
has not imported one keeps the mock's own. In every environment the tables
carry the practice names operators resolved for good (ADR 0073), the
catalog's days and turnaround (ADR 0074) and the laboratory's particular
prices (ADR 0096).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable

import structlog

from app.domain.tenant import Tenant as TenantConfig
from app.providers.labwin import LabWinError, LabWinProvider
from app.services.gates import ContextAliases, GateTables
from app.services.practice_prices import ParticularPrice
from app.services.study_preparation import Preparation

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
        # tenant slug → its practice catalog as Nomen rows (empty: none).
        catalog_nomen: Callable[[str], Awaitable[list[dict]]] | None = None,
        # tenant slug → ObraSoc rows synthesized from the Postgres coverage
        # config, for a lab without LabWin's API (ADR 0100). Empty: none.
        coverage_obrasoc: Callable[[str], Awaitable[list[dict]]] | None = None,
        # tenant slug → names an operator resolved for good (ADR 0073).
        practice_aliases: Callable[[str], Awaitable[dict[str, tuple[str, ...]]]] | None = None,
        # tenant slug → names that only hold next to others in the order (ADR 0091).
        context_aliases: Callable[[str], Awaitable[ContextAliases]] | None = None,
        # tenant slug → its catalog's days and turnaround per abbreviation (ADR 0074).
        practice_timing: Callable[[str], Awaitable[dict[str, tuple[tuple[int, ...], int]]]]
        | None = None,
        # tenant slug → its particular prices by `prices_key` (ADR 0096).
        practice_prices: Callable[[str], Awaitable[dict[str, ParticularPrice]]] | None = None,
        # tenant slug → the abbreviations it does not do (ADR 0103).
        practice_not_done: Callable[[str], Awaitable[frozenset[str]]] | None = None,
        study_preparations: Callable[[str], Awaitable[dict[str, Preparation]]] | None = None,
    ):
        self._tenants = tenants_by_slug
        self._ttl = ttl_seconds
        self._provider_factory = provider_factory
        self._clock = clock
        self._cache: dict[str, tuple[float, GateTables]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._catalog_nomen = catalog_nomen
        self._coverage_obrasoc = coverage_obrasoc
        self._practice_aliases = practice_aliases
        self._context_aliases = context_aliases
        self._practice_timing = practice_timing
        self._practice_prices = practice_prices
        self._practice_not_done = practice_not_done
        self._study_preparations = study_preparations

    def invalidate(self, tenant_slug: str) -> None:
        """Drop the tenant's copy: the next read fetches again."""
        self._cache.pop(tenant_slug, None)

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
        return self._provider_factory(sede.labwin_base_url, sede.labwin_token())

    async def _fetch(self, tenant_slug: str) -> GateTables:
        tenant = self._tenants.get(tenant_slug)
        if tenant is not None and not tenant.has_labwin_api:
            return await self._fetch_from_postgres(tenant_slug)
        return await self._fetch_from_provider(tenant_slug)

    async def _fetch_from_postgres(self, tenant_slug: str) -> GateTables:
        """A lab without LabWin's API (ADR 0100): the gate tables come entirely
        from Postgres — the imported catalog is the Nomen, the coverage config is
        the ObraSoc, Medicos is empty — with no provider and no HTTP."""
        nomen = await self._catalog_nomen(tenant_slug) if self._catalog_nomen else []
        obrasoc = await self._coverage_obrasoc(tenant_slug) if self._coverage_obrasoc else []
        return await self._build(tenant_slug, nomen=nomen, obrasoc=obrasoc, medicos=[])

    async def _fetch_from_provider(self, tenant_slug: str) -> GateTables:
        provider = self._provider(tenant_slug)
        if provider is None:
            raise TablesUnavailable(f"tenant {tenant_slug} has no LabWin sede")
        nomen, obrasoc, medicos = await asyncio.gather(
            provider.fetch_table("Nomen"),
            provider.fetch_table("ObraSoc"),
            provider.fetch_table("Medicos"),
        )
        if self._catalog_nomen is not None and await provider.is_mock():
            catalog = await self._catalog_nomen(tenant_slug)
            if catalog:
                nomen = catalog
        return await self._build(tenant_slug, nomen=nomen, obrasoc=obrasoc, medicos=medicos)

    async def _build(
        self, tenant_slug: str, *, nomen: list[dict], obrasoc: list[dict], medicos: list[dict]
    ) -> GateTables:
        aliases = await self._practice_aliases(tenant_slug) if self._practice_aliases else {}
        context = await self._context_aliases(tenant_slug) if self._context_aliases else {}
        timing = await self._practice_timing(tenant_slug) if self._practice_timing else {}
        prices = await self._practice_prices(tenant_slug) if self._practice_prices else {}
        not_done = (
            await self._practice_not_done(tenant_slug) if self._practice_not_done else frozenset()
        )
        preparations = (
            await self._study_preparations(tenant_slug) if self._study_preparations else {}
        )
        tables = GateTables(
            nomen=nomen,
            obrasoc=obrasoc,
            medicos=medicos,
            aliases=aliases,
            context_aliases=context,
            timing=timing,
            prices=prices,
            not_done=not_done,
            preparations=preparations,
        )
        if not tables.usable():
            raise TablesUnavailable(f"tenant {tenant_slug}: Nomen or ObraSoc came back empty")
        return tables
