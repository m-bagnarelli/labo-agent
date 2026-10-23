"""Load studies remembered for good (ADR 0073/0079) from a CSV — the
laboratory's validated synonyms (roadmap «Study synonyms from the
laboratory») — into every laboratory's `practice_aliases`: synonyms are
global (roadmap «Study synonyms», 2026-10-21). `--tenant` loads one only.

    python -m scripts.seed_practice_aliases --file data/practice_aliases_labdemo.csv
    python -m scripts.seed_practice_aliases --tenant labdemo --file aliases.csv --dry-run

The CSV has a header and two columns: `escrito` (the study as an order or a
patient writes it) and `abrevs` (its LabWin abbreviations, exact case, joined
by `+`: «UROCULTIVO;RDC+TIP+ATB»). An optional `si_pide` column, found by its
header, makes a study conditional (ADR 0091): it only means its practices when
the same order also asks for one of these, joined by `+` («TG;TGL» with
`si_pide` «COL+HDR+HDL+LDL»). Other extra columns are ignored.

Nothing is written unless every row checks out for every laboratory: each
abbreviation is in that laboratory's practice catalog (the matcher silently
ignores a remembered study whose practices are not all in Nomen), each text
has an `alias_key`, and no two rows share a key with different practices.
Rows upsert by key and the script never deletes. What a person did in the
panel is never undone (ADR 0098): a synonym an operator added or edited
(`origin` panel) is left as it is, and one removed from the panel is not
brought back; the script lists those whose file row differs, so the file can
be brought in line. Only rows the file wrote (`origin` file) are updated.

Checked against `practice_catalog`, the Nomen of every environment that runs
with the mock LabWin. A laboratory with no catalog is skipped. Production
has one laboratory today; loading there waits for its Nomen.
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
from app.repositories.practice_aliases import FILE, AliasState, PracticeAliasRepository
from app.repositories.practices import PracticeRepository
from app.services.coverage_import import ImportFileError, read_csv
from app.services.gates import alias_key

DEFAULT_FILE = Path(__file__).resolve().parent.parent / "data" / "practice_aliases_labdemo.csv"


@dataclass
class Plan:
    """What a file would do: the rows to write, and why it cannot if not."""

    # (written, [(abrev, nombre)], [abrev the order must also have, any] or
    # None) in file order, one per key: only what is new or changed in a row
    # the file wrote.
    rows: list[tuple[str, list[tuple[str, str]], list[str] | None]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    added: int = 0
    replaced: int = 0
    unchanged: int = 0
    # File rows left alone because a person changed or removed that synonym
    # in the panel: «TG: panel TGL si pide COL, file TGL».
    kept: list[str] = field(default_factory=list)


def _describe(abrevs: tuple[str, ...], requires: frozenset[str] | None) -> str:
    text = "+".join(abrevs)
    return f"{text} si pide {'+'.join(sorted(requires))}" if requires else text


def plan_aliases(
    lines: list[list[str]],
    catalog: dict[str, str],
    existing: dict[str, AliasState],
) -> Plan:
    """Check a parsed CSV against the catalog (abbreviation → name) and the
    tenant's synonyms (key → state, removed ones included)."""
    plan = Plan()
    header = [c.strip().casefold() for c in lines[0]] if lines else []
    if header[:2] != ["escrito", "abrevs"]:
        plan.problems.append("la primera fila tiene que ser «escrito;abrevs»")
        return plan
    condition_at = header.index("si_pide") if "si_pide" in header else None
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
        requires = [
            a.strip()
            for a in (
                line[condition_at] if condition_at is not None and len(line) > condition_at else ""
            ).split("+")
            if a.strip()
        ]
        missing = [a for a in abrevs + tuple(requires) if a not in catalog]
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
        condition = frozenset(requires) or None
        state = existing.get(key)
        if state is not None and state.deleted:
            plan.kept.append(
                f"«{written}»: quitado en el panel; el archivo dice {_describe(abrevs, condition)}"
            )
            continue
        if state is not None and state.abbreviations == abrevs and state.requires_any == condition:
            plan.unchanged += 1
            continue
        if state is not None and state.origin != FILE:
            plan.kept.append(
                f"«{written}»: el panel dice {_describe(state.abbreviations, state.requires_any)}; "
                f"el archivo dice {_describe(abrevs, condition)}"
            )
            continue
        plan.rows.append((written, [(a, catalog[a]) for a in abrevs], requires or None))
        if state is None:
            plan.added += 1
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
                plan = plan_aliases(lines, catalog, await aliases.states(tenant.id))
                problems += [f"{tenant.slug}: {problem}" for problem in plan.problems]
                plans.append((tenant, plan))
            if not plans:
                raise SystemExit("no laboratory has a practice catalog: run scripts.seed_practices")
            if problems:
                raise SystemExit(
                    f"{len(problems)} problems, nothing written:\n  " + "\n  ".join(problems)
                )
            summaries = [
                f"{tenant.slug}: {plan.added} new, {plan.replaced} replaced, "
                f"{plan.unchanged} unchanged, {len(plan.kept)} left as the panel has them"
                + "".join(f"\n    {line}" for line in plan.kept)
                for tenant, plan in plans
            ]
            if dry_run:
                print("dry run, nothing written —\n  " + "\n  ".join(summaries))
                return
            for tenant, plan in plans:
                for written, practices, requires in plan.rows:
                    await aliases.remember(
                        tenant.id, written, practices, None, requires, origin=FILE
                    )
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
