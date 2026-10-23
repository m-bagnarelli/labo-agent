"""Studies remembered for good: «usar siempre esta» or added from the panel,
each resolved to one Nomen practice or several (ADR 0073/0079). Synonyms are
global: what an operator remembers or removes applies to every laboratory
that can hold it (ADR 0079 amendment, 2026-10-21).

A synonym removed from the panel keeps its row, marked `deleted_at`, so a
reload of the file does not bring it back; every read here skips it. A row
remembers who last wrote it (`origin`): the file's loader updates only rows
the file wrote (ADR 0098)."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models import PracticeAlias, PracticeRecord, Tenant
from app.services.gates import ContextAliases, alias_key

# Who writes a synonym (ADR 0098).
FILE = "file"
PANEL = "panel"

LIVE = PracticeAlias.deleted_at.is_(None)


@dataclass(frozen=True)
class AliasState:
    """A laboratory's synonym as the file's loader compares it."""

    abbreviations: tuple[str, ...]
    requires_any: frozenset[str] | None
    origin: str
    deleted: bool


class PracticeAliasRepository:
    def __init__(self, session: AsyncSession):
        self._session = session

    async def count(self, tenant_id: uuid.UUID) -> int:
        result = await self._session.execute(
            select(func.count())
            .select_from(PracticeAlias)
            .where(PracticeAlias.tenant_id == tenant_id, LIVE)
        )
        return result.scalar_one()

    async def list_aliases(self, tenant_id: uuid.UUID) -> list[PracticeAlias]:
        rows = await self._session.execute(
            select(PracticeAlias)
            .where(PracticeAlias.tenant_id == tenant_id, LIVE)
            .order_by(PracticeAlias.written)
        )
        return list(rows.scalars().all())

    async def keys_by_slug(self, tenant_slug: str) -> dict[str, tuple[str, ...]]:
        """`alias_key` → abbreviations, what the matcher reads. Only the
        studies that always mean their practices: the conditional ones are
        `context_by_slug`."""
        rows = await self._session.execute(
            select(PracticeAlias.name_key, PracticeAlias.practices)
            .join(Tenant, Tenant.id == PracticeAlias.tenant_id)
            .where(Tenant.slug == tenant_slug, LIVE, PracticeAlias.requires_any.is_(None))
        )
        return {key: abbrevs for key, practices in rows.all() if (abbrevs := _abbrevs(practices))}

    async def context_by_slug(self, tenant_slug: str) -> ContextAliases:
        """`alias_key` → (abbreviations, what the order must also ask for):
        studies that only mean their practices next to others (ADR 0091)."""
        rows = await self._session.execute(
            select(PracticeAlias.name_key, PracticeAlias.practices, PracticeAlias.requires_any)
            .join(Tenant, Tenant.id == PracticeAlias.tenant_id)
            .where(Tenant.slug == tenant_slug, LIVE, PracticeAlias.requires_any.is_not(None))
        )
        return {
            key: (abbrevs, required)
            for key, practices, requires in rows.all()
            if (abbrevs := _abbrevs(practices))
            and (required := frozenset(str(a) for a in requires or () if a))
        }

    async def states(self, tenant_id: uuid.UUID) -> dict[str, AliasState]:
        """Every synonym of a laboratory, removed ones included, by key: what
        the file's loader compares a row against."""
        rows = await self._session.execute(
            select(PracticeAlias).where(PracticeAlias.tenant_id == tenant_id)
        )
        return {
            row.name_key: AliasState(
                abbreviations=_abbrevs(row.practices),
                requires_any=frozenset(str(a) for a in row.requires_any)
                if row.requires_any
                else None,
                origin=row.origin,
                deleted=row.deleted_at is not None,
            )
            for row in rows.scalars().all()
        }

    async def remember(
        self,
        tenant_id: uuid.UUID,
        written: str,
        practices: list[tuple[str, str]],
        operator_id: uuid.UUID | None,
        requires_any: list[str] | None = None,
        *,
        origin: str = PANEL,
    ) -> None:
        """One study → its practices as (abbreviation, Nomen name);
        remembering it again replaces them, and its condition: an operator's
        «usar siempre» or a panel add (no `requires_any`) makes it
        unconditional. It also brings back a removed one."""
        values = {
            "id": uuid.uuid4(),
            "tenant_id": tenant_id,
            "written": written[:255],
            "name_key": alias_key(written)[:255],
            "practices": [{"abrev": a, "nombre": n[:255]} for a, n in practices],
            "operator_id": operator_id,
            "requires_any": list(requires_any) if requires_any else None,
            "origin": origin,
            "deleted_at": None,
        }
        stmt = insert(PracticeAlias).values(**values)
        stmt = stmt.on_conflict_do_update(
            constraint="uq_practice_alias_name",
            set_={
                k: stmt.excluded[k]
                for k in (
                    "written",
                    "practices",
                    "operator_id",
                    "requires_any",
                    "origin",
                    "deleted_at",
                )
            },
        )
        await self._session.execute(stmt)

    async def remember_everywhere(
        self,
        tenant_id: uuid.UUID,
        written: str,
        practices: list[tuple[str, str]],
        operator_id: uuid.UUID | None,
        requires_any: list[str] | None = None,
    ) -> list[str]:
        """`remember` in the operator's laboratory, whose Nomen the caller
        already checked, and in every other one whose practice catalog has
        each abbreviation under the same name as the operator's catalog: an
        abbreviation is a laboratory's own («HCG»), so a laboratory where it
        names another practice, or with no catalog, is left out. Returns the
        slugs written, so their bot tables can be refreshed. A condition's
        practices (ADR 0091) must be there too."""
        abbrevs = sorted({a for a, _ in practices} | set(requires_any or ()))
        ours = aliased(PracticeRecord)
        theirs = aliased(PracticeRecord)
        others = await self._session.execute(
            select(theirs.tenant_id)
            .join(ours, (ours.abrev == theirs.abrev) & (ours.nombre == theirs.nombre))
            .where(
                ours.tenant_id == tenant_id,
                ours.abrev.in_(abbrevs),
                theirs.tenant_id != tenant_id,
            )
            .group_by(theirs.tenant_id)
            .having(func.count(func.distinct(theirs.abrev)) == len(abbrevs))
        )
        tenant_ids = [tenant_id, *others.scalars().all()]
        for target in tenant_ids:
            await self.remember(target, written, practices, operator_id, requires_any)
        return await self._slugs(tenant_ids)

    async def delete_everywhere(
        self, tenant_id: uuid.UUID, alias_id: uuid.UUID
    ) -> list[str] | None:
        """Forget the operator's laboratory's study `alias_id` in every
        laboratory that has the same study. None when the operator's
        laboratory has no such row; else the slugs it was removed from. The
        rows stay, marked removed, so the file's loader leaves them out."""
        key = (
            await self._session.execute(
                select(PracticeAlias.name_key).where(
                    PracticeAlias.tenant_id == tenant_id, PracticeAlias.id == alias_id, LIVE
                )
            )
        ).scalar_one_or_none()
        if key is None:
            return None
        removed = await self._session.execute(
            update(PracticeAlias)
            .where(PracticeAlias.name_key == key, LIVE)
            .values(deleted_at=datetime.now(UTC), origin=PANEL)
            .returning(PracticeAlias.tenant_id)
        )
        return await self._slugs(list(removed.scalars().all()))

    async def _slugs(self, tenant_ids: list[uuid.UUID]) -> list[str]:
        rows = await self._session.execute(
            select(Tenant.slug).where(Tenant.id.in_(tenant_ids)).order_by(Tenant.slug)
        )
        return list(rows.scalars().all())


def _abbrevs(practices: list | None) -> tuple[str, ...]:
    return tuple(str(p["abrev"]) for p in practices or () if p.get("abrev"))
