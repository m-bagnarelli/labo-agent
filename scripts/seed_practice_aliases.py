"""Load studies remembered for good (ADR 0073/0079) from a CSV — the
laboratory's validated synonyms (roadmap «Study synonyms from the
laboratory») — into every laboratory's `practice_aliases`: synonyms are
global (roadmap «Study synonyms», 2026-10-21). `--tenant` loads one only.

    python -m scripts.seed_practice_aliases --file data/practice_aliases_labdemo.csv
    python -m scripts.seed_practice_aliases --tenant labdemo --file aliases.csv --dry-run

The CSV has a header and two columns: `escrito` (the study as an order or a
patient writes it) and `abrevs` (its LabWin abbreviations, exact case, joined
by `+`: «UROCULTIVO;RDC+TIP+ATB»). Extra columns are ignored.

Nothing is written unless every row checks out for every laboratory: each
abbreviation is in that laboratory's practice catalog (the matcher silently
ignores a remembered study whose practices are not all in Nomen), each text
has an `alias_key`, and no two rows share a key with different practices.
Rows upsert by key and the script never deletes: studies remembered from the
panel stay.

Checked against `practice_catalog`, the Nomen of every environment that runs
with the mock LabWin. A laboratory with no catalog is skipped: production
reads Nomen from the laboratory's LabWin, and loading there waits for it.
The abbreviations are each laboratory's own; while every laboratory shares
one catalog that is safe. A laboratory with a different catalog needs the
synonyms mapped to its own codes first. The bot sees the new studies when
its table cache expires (10 minutes) or on restart.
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


async def main(tenant_slug: str | None, path: Path, dry_run: bool) -> None:
    try:
        lines = read_csv(path.read_bytes())
    except ImportFileError as exc:
        raise SystemExit(str(exc)) from exc
    settings = get_settings()
    engine, sessionmaker = create_engine_and_sessionmaker(settings.database_url)
    try:
        async with sessionmaker() as session, session.begin():
            query = select(Tenant).order_by(Tenant.slug)
            if tenant_slug is not None:
                query = query.where(Tenant.slug == tenant_slug)
            tenants = list((await session.execute(query)).scalars())
            if not tenants:
                raise SystemExit(
                    f"no tenant {tenant_slug!r}: run scripts.seed_tenants first"
                    if tenant_slug
                    else "no tenants: run scripts.seed_tenants first"
                )
            aliases = PracticeAliasRepository(session)
            # Every laboratory is checked before any is written: one bad row
            # anywhere leaves them all as they were.
            plans: list[tuple[Tenant, Plan]] = []
            problems: list[str] = []
            for tenant in tenants:
                catalog = {
                    e.abrev: e.nombre
                    for e in await PracticeRepository(session).list_by_slug(tenant.slug)
                }
                if not catalog:
                    if tenant_slug is not None:
                        raise SystemExit(
                            f"{tenant.slug} has no practice catalog: run scripts.seed_practices"
                        )
                    # Production reads Nomen from the laboratory's LabWin: no
                    # catalog to check against, so nothing is loaded there yet.
                    print(f"{tenant.slug}: no practice catalog, skipped")
                    continue
                plan = plan_aliases(lines, catalog, await aliases.keys_by_slug(tenant.slug))
                problems += [f"{tenant.slug}: {problem}" for problem in plan.problems]
                plans.append((tenant, plan))
            if not plans:
                raise SystemExit("no laboratory has a practice catalog: run scripts.seed_practices")
            if problems:
                raise SystemExit(
                    f"{len(problems)} problems, nothing written:\n  " + "\n  ".join(problems)
                )
            summaries = [
                f"{len(plan.rows)} studies for {tenant.slug}: {plan.added} new, "
                f"{plan.replaced} replaced, {plan.unchanged} unchanged"
                for tenant, plan in plans
            ]
            if dry_run:
                print("dry run, nothing written —\n  " + "\n  ".join(summaries))
                return
            for tenant, plan in plans:
                for written, practices in plan.rows:
                    await aliases.remember(tenant.id, written, practices, None)
        print("remembered —\n  " + "\n  ".join(summaries))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--tenant", help="one laboratory only (default: every laboratory with a catalog)"
    )
    parser.add_argument("--file", type=Path, default=DEFAULT_FILE)
    parser.add_argument("--dry-run", action="store_true", help="check and count, write nothing")
    args = parser.parse_args()
    asyncio.run(main(args.tenant, args.file, args.dry_run))
