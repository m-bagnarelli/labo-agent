"""Coverage persistence: a tenant's insurer list and its revisions (ADR 0067).

`save` is the only write: it turns the current rows into the given list
(update in place by `name_key`, insert, delete) and records a revision with the
whole list afterwards, in the caller's transaction. The highest revision id is
the current version, which is what the runtime cache keys on.

Writes to one tenant's list are serialized by a transaction-scoped advisory
lock (`lock`, also taken by `save`): without it two concurrent saves could
commit in the opposite order of their revision ids, pairing the "current"
revision with the other transaction's rows.
"""

import uuid

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.models import CoverageRecord, CoverageRevision, Operator, Tenant
from app.providers.knowledge import CoverageEntry, normalize

_FIELDS = tuple(CoverageEntry.model_fields)
# Two-key advisory locks live apart from the one-bigint keys that conversations
# use (`ConversationRepository.acquire_lock`); 67 = ADR 0067.
_LOCK_CLASS = 67


class DuplicateInsurer(ValueError):
    """Two entries collapse to the same name once normalized: the matcher
    could not tell them apart, so the list is refused as a whole."""

    def __init__(self, names: list[str]):
        super().__init__(f"duplicate insurer names: {names}")
        self.names = names


def _to_entry(row: CoverageRecord) -> CoverageEntry:
    return CoverageEntry(**{name: getattr(row, name) for name in _FIELDS})


class CoverageRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def lock(self, tenant_id: uuid.UUID) -> None:
        key = int.from_bytes(tenant_id.bytes[:4], "big", signed=True)
        await self._session.execute(select(func.pg_advisory_xact_lock(_LOCK_CLASS, key)))

    async def current_revision_id(self, tenant_id: uuid.UUID) -> int | None:
        result = await self._session.execute(
            select(func.max(CoverageRevision.id)).where(CoverageRevision.tenant_id == tenant_id)
        )
        return result.scalar_one_or_none()

    async def list_revisions(
        self, tenant_id: uuid.UUID, limit: int
    ) -> list[tuple[CoverageRevision, str | None]]:
        """Newest first, with the operator's username; snapshots not loaded."""
        rows = await self._session.execute(
            select(CoverageRevision, Operator.username)
            .outerjoin(Operator, Operator.id == CoverageRevision.operator_id)
            .where(CoverageRevision.tenant_id == tenant_id)
            .options(defer(CoverageRevision.snapshot))
            .order_by(CoverageRevision.id.desc())
            .limit(limit)
        )
        return [(revision, username) for revision, username in rows.all()]

    async def get_revision(self, tenant_id: uuid.UUID, revision_id: int) -> CoverageRevision | None:
        revision = await self._session.get(CoverageRevision, revision_id)
        if revision is None or revision.tenant_id != tenant_id:
            return None
        return revision

    async def latest_revision_id(self, tenant_slug: str) -> int | None:
        result = await self._session.execute(
            select(func.max(CoverageRevision.id))
            .join(Tenant, Tenant.id == CoverageRevision.tenant_id)
            .where(Tenant.slug == tenant_slug)
        )
        return result.scalar_one_or_none()

    async def count(self, tenant_id: uuid.UUID) -> int:
        result = await self._session.execute(
            select(func.count())
            .select_from(CoverageRecord)
            .where(CoverageRecord.tenant_id == tenant_id)
        )
        return result.scalar_one()

    async def list_entries(self, tenant_id: uuid.UUID) -> list[CoverageEntry]:
        rows = await self._session.execute(
            select(CoverageRecord)
            .where(CoverageRecord.tenant_id == tenant_id)
            .order_by(CoverageRecord.position, CoverageRecord.name_key)
        )
        return [_to_entry(row) for row in rows.scalars()]

    async def list_entries_by_slug(self, tenant_slug: str) -> list[CoverageEntry]:
        rows = await self._session.execute(
            select(CoverageRecord)
            .join(Tenant, Tenant.id == CoverageRecord.tenant_id)
            .where(Tenant.slug == tenant_slug)
            .order_by(CoverageRecord.position, CoverageRecord.name_key)
        )
        return [_to_entry(row) for row in rows.scalars()]

    async def save(
        self,
        tenant_id: uuid.UUID,
        entries: list[CoverageEntry],
        *,
        source: str,
        operator_id: uuid.UUID | None = None,
        renamed: dict[str, str] | None = None,
    ) -> CoverageRevision:
        """Make `entries` the tenant's whole list, in that order, and record
        the revision.

        `renamed` maps a new `name_key` to the key it replaces, so a rename
        updates that row in place and reads as a change, not an add + remove.
        """
        await self.lock(tenant_id)
        incoming: dict[str, CoverageEntry] = {}
        duplicates: list[str] = []
        for entry in entries:
            key = normalize(entry.name)
            if key in incoming:
                duplicates.append(entry.name)
            incoming[key] = entry
        if duplicates:
            raise DuplicateInsurer(duplicates)

        current = {
            row.name_key: row
            for row in (
                await self._session.execute(
                    select(CoverageRecord)
                    .where(CoverageRecord.tenant_id == tenant_id)
                    .order_by(CoverageRecord.position, CoverageRecord.name_key)
                )
            ).scalars()
        }
        for new_key, old_key in (renamed or {}).items():
            if new_key in incoming and new_key not in current and old_key not in incoming:
                row = current.pop(old_key, None)
                if row is not None:
                    row.name_key = new_key
                    current[new_key] = row
        before_order = sorted(current, key=lambda k: current[k].position)
        added, changed = [], []
        for position, (key, entry) in enumerate(incoming.items()):
            row = current.get(key)
            if row is None:
                self._session.add(
                    CoverageRecord(
                        tenant_id=tenant_id, name_key=key, position=position, **entry.model_dump()
                    )
                )
                added.append(entry.name)
                continue
            if _to_entry(row) != entry:
                for name, value in entry.model_dump().items():
                    setattr(row, name, value)
                changed.append(entry.name)
            row.position = position
        removed = [row.name for key, row in current.items() if key not in incoming]
        if removed:
            await self._session.execute(
                delete(CoverageRecord).where(
                    CoverageRecord.tenant_id == tenant_id,
                    CoverageRecord.name_key.in_([k for k in current if k not in incoming]),
                )
            )

        # The rows both lists share, compared in order: a pure reorder is a
        # change too (the lab keeps its list in its own order).
        kept_before = [k for k in before_order if k in incoming]
        kept_after = [k for k in incoming if k in current]
        revision = CoverageRevision(
            tenant_id=tenant_id,
            operator_id=operator_id,
            source=source,
            summary={
                "added": added,
                "changed": changed,
                "removed": removed,
                "reordered": kept_before != kept_after,
            },
            snapshot=[entry.model_dump() for entry in incoming.values()],
        )
        self._session.add(revision)
        await self._session.flush()
        return revision
