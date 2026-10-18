"""Load studies remembered for good (ADR 0073/0079) from a CSV — the
laboratory's validated synonyms (roadmap «Study synonyms from the
laboratory») — into a tenant's `practice_aliases`.

    python -m scripts.seed_practice_aliases --file data/practice_aliases_labdemo.csv
    python -m scripts.seed_practice_aliases --tenant labdemo --file aliases.csv --dry-run

The CSV has a header and two columns: `escrito` (the study as an order or a
patient writes it) and `abrevs` (its LabWin abbreviations, exact case, joined
by `+`: «UROCULTIVO;RDC+TIP+ATB»). Extra columns are ignored.

Nothing is written unless every row checks out: each abbreviation is in the
tenant's practice catalog (the matcher silently ignores a remembered study
whose practices are not all in Nomen), each text has an `alias_key`, and no
two rows share a key with different practices. Rows upsert by key and the
script never deletes: studies remembered from the panel stay.

Checked against `practice_catalog`, the Nomen of every environment that runs
with the mock LabWin. Production reads Nomen from the laboratory's LabWin:
loading there waits for it. The bot sees the new studies when its table cache
expires (10 minutes) or on restart.
"""

import argparse
import asyncio
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select

from app.config import get_settings
from app.db import create_engine_and_sessionmaker
from app.models import Tenant
from app.repositories.practice_aliases import PracticeAliasRepository
from app.repositories.practices import PracticeRepository
from app.services.coverage_import import ImportFileError, read_csv
from app.services.gates import alias_key

DEFAULT_FILE = Path(__file__).resolve().parent.parent / "data" / "practice_aliases_labdemo.csv"


@dataclass
class Plan:
    """What a file would do: the rows to write, and why it cannot if not."""

    # (written, [(abrev, nombre)]) in file order, one per key.
    rows: list[tuple[str, list[tuple[str, str]]]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    added: int = 0
    replaced: int = 0
    unchanged: int = 0


def plan_aliases(
    lines: list[list[str]],
    catalog: dict[str, str],
    existing: dict[str, tuple[str, ...]],
) -> Plan:
    """Check a parsed CSV against the catalog (abbreviation → name) and the
    tenant's remembered studies (key → abbreviations)."""
    plan = Plan()
    if not lines or [c.strip().casefold() for c in lines[0][:2]] != ["escrito", "abrevs"]:
        plan.problems.append("la primera fila tiene que ser «escrito;abrevs»")
        return plan
    seen: dict[str, tuple[int, str, tuple[str, ...]]] = {}
    for number, line in enumerate(lines[1:], start=2):
        written = (line[0] if line else "").strip()
        abrevs = tuple(
            a.strip() for a in (line[1] if len(line) > 1 else "").split("+") if a.strip()
        )
        if not written and not abrevs:
            continue
        key = alias_key(written)
        if not key or not abrevs:
            plan.problems.append(f"fila {number}: «{written}» sin texto o sin abreviaturas")
            continue
        missing = [a for a in abrevs if a not in catalog]
        if missing:
            plan.problems.append(
                f"fila {number}: «{written}» → {', '.join(missing)} no está en el catálogo"
            )
            continue
        if key in seen:
            other_number, other_written, other_abrevs = seen[key]
            if other_abrevs != abrevs:
                plan.problems.append(
                    f"fila {number}: «{written}» → {'+'.join(abrevs)} tiene la misma clave que "
                    f"la fila {other_number} «{other_written}» → {'+'.join(other_abrevs)}"
                )
            continue
        seen[key] = (number, written, abrevs)
        plan.rows.append((written, [(a, catalog[a]) for a in abrevs]))
        if key not in existing:
            plan.added += 1
        elif existing[key] == abrevs:
            plan.unchanged += 1
        else:
            plan.replaced += 1
    return plan


async def main(tenant_slug: str, path: Path, dry_run: bool) -> None:
    try:
        lines = read_csv(path.read_bytes())
    except ImportFileError as exc:
        raise SystemExit(str(exc)) from exc
    settings = get_settings()
    engine, sessionmaker = create_engine_and_sessionmaker(settings.database_url)
    try:
        async with sessionmaker() as session, session.begin():
            tenant = (
                await session.execute(select(Tenant).where(Tenant.slug == tenant_slug))
            ).scalar_one_or_none()
            if tenant is None:
                raise SystemExit(f"no tenant {tenant_slug!r}: run scripts.seed_tenants first")
            catalog = {
                e.abrev: e.nombre
                for e in await PracticeRepository(session).list_by_slug(tenant_slug)
            }
            if not catalog:
                raise SystemExit(
                    f"{tenant_slug} has no practice catalog: run scripts.seed_practices"
                )
            aliases = PracticeAliasRepository(session)
            plan = plan_aliases(lines, catalog, await aliases.keys_by_slug(tenant_slug))
            if plan.problems:
                raise SystemExit(
                    f"{len(plan.problems)} problems, nothing written:\n  "
                    + "\n  ".join(plan.problems)
                )
            summary = (
                f"{len(plan.rows)} studies for {tenant_slug}: {plan.added} new, "
                f"{plan.replaced} replaced, {plan.unchanged} unchanged"
            )
            if dry_run:
                print(f"dry run, nothing written — {summary}")
                return
            for written, practices in plan.rows:
                await aliases.remember(tenant.id, written, practices, None)
        print(f"remembered {summary}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--tenant", default="labdemo")
    parser.add_argument("--file", type=Path, default=DEFAULT_FILE)
    parser.add_argument("--dry-run", action="store_true", help="check and count, write nothing")
    args = parser.parse_args()
    asyncio.run(main(args.tenant, args.file, args.dry_run))
