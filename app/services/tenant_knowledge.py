"""Per-tenant knowledge for the desk: coverage from Postgres, studies from the
existing provider (ADR 0067).

`KnowledgeDirectory.for_tenant(slug)` returns the `KnowledgeSource` a turn
reads. Coverage is cached per tenant and keyed on the latest revision id, so an
edit in the panel is seen on the next turn at the cost of one small query.

Transitional bridge: a tenant with no coverage revision yet (never imported)
still reads the Google Sheet through `KnowledgeProvider`, as before. It goes
away once every tenant is migrated. A tenant whose list is empty raises
`KnowledgeUnavailable` — the desk then asks or hands off; an empty list must
never make the bot say "no trabajamos con esa obra social" (ADR 0051).
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.providers.knowledge import (
    CoverageEntry,
    KnowledgeProvider,
    KnowledgeUnavailable,
    StudyEntry,
)
from app.repositories.coverage import CoverageRepository


class KnowledgeDirectory:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        *,
        studies: KnowledgeProvider | None,
        sheet_bridge: KnowledgeProvider | None = None,
    ):
        self._sessionmaker = sessionmaker
        self._studies = studies
        self._bridge = sheet_bridge
        # tenant slug -> (revision id, entries)
        self._cache: dict[str, tuple[int, list[CoverageEntry]]] = {}

    def for_tenant(self, tenant_slug: str) -> TenantKnowledge:
        return TenantKnowledge(self, tenant_slug)

    async def coverage(self, tenant_slug: str) -> list[CoverageEntry]:
        try:
            async with self._sessionmaker() as session:
                repo = CoverageRepository(session)
                revision = await repo.latest_revision_id(tenant_slug)
                if revision is None:
                    entries = None
                else:
                    cached = self._cache.get(tenant_slug)
                    if cached is not None and cached[0] == revision:
                        entries = cached[1]
                    else:
                        entries = await repo.list_entries_by_slug(tenant_slug)
                        self._cache[tenant_slug] = (revision, entries)
        except Exception as exc:  # the caller treats it like Sheets down
            raise KnowledgeUnavailable(f"coverage unreadable: {exc}") from exc
        if entries is None:
            if self._bridge is None:
                raise KnowledgeUnavailable(f"tenant {tenant_slug} has no coverage configured")
            return await self._bridge.list_coverage()
        if not entries:
            raise KnowledgeUnavailable(f"tenant {tenant_slug} coverage list is empty")
        return entries

    async def study(self, name: str) -> StudyEntry | None:
        if self._studies is None:
            raise KnowledgeUnavailable("studies not configured")
        return await self._studies.get_study(name)


class TenantKnowledge:
    """The `KnowledgeSource` one tenant's turns read."""

    def __init__(self, directory: KnowledgeDirectory, tenant_slug: str):
        self._directory = directory
        self._tenant = tenant_slug

    async def list_coverage(self) -> list[CoverageEntry]:
        return await self._directory.coverage(self._tenant)

    async def get_study(self, name: str) -> StudyEntry | None:
        return await self._directory.study(name)
