"""Load a laboratory's particular price list (ADR 0096) from a CSV into
`practice_prices`, replacing the list it had. Prices are each laboratory's
own: `--tenant` is required.

    python -m scripts.seed_practice_prices --tenant dralorenzatti \
        --file data/practice_prices_dralorenzatti.csv --valid-from 2026-03-07 \
        --source "VALORES PARTICULARES MARZO 2026.xlsx"
    python -m scripts.seed_practice_prices --tenant dralorenzatti --valid-from 2026-03-07 --dry-run

The CSV has a header and three columns: `estudio` (the study as the list
writes it), `abrevs` (its LabWin abbreviations, exact case, joined by `+`:
«UROCULTIVO;RDC+TIP+ATB;20000») and `precio` (whole pesos; «$ 20.000» reads
too). A row with no abbreviations is a study still to map — the laboratory
has not confirmed which practice it is — and is left out, counted. Other
columns are ignored (the data file keeps the proposed mapping there).

Nothing is written unless every mapped row checks out: each abbreviation is in
the laboratory's practice catalog, each price is a whole number above zero,
and no two rows price the same set of practices differently. The bot sees
the new list when its table cache expires (10 minutes) or on restart.
"""

import argparse
import asyncio
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from sqlalchemy import select

from app.config import get_settings
from app.db import create_engine_and_sessionmaker
from app.models import Tenant
from app.repositories.practice_prices import PracticePriceRepository
from app.repositories.practices import PracticeRepository
from app.services.coverage_import import ImportFileError, read_csv
from app.services.practice_prices import prices_key

DEFAULT_FILE = Path(__file__).resolve().parent.parent / "data" / "practice_prices_dralorenzatti.csv"


@dataclass
class Plan:
    """What a file would do: the rows to write, and why it cannot if not."""

    # (written, [abrev], amount) in file order, one per set of practices.
    rows: list[tuple[str, list[str], int]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    unmapped: list[str] = field(default_factory=list)


def parse_amount(raw: str) -> int | None:
    """«17000», «17.000», «$ 17.000» → 17000. Cents or anything else: None."""
    digits = re.sub(r"[$\s.]", "", raw or "")
    return int(digits) if digits.isdigit() and int(digits) > 0 else None


def plan_prices(lines: list[list[str]], catalog: set[str]) -> Plan:
    """Check a parsed CSV against the laboratory's catalog abbreviations."""
    plan = Plan()
    header = [c.strip().casefold() for c in lines[0]] if lines else []
    if header[:3] != ["estudio", "abrevs", "precio"]:
        plan.problems.append("la primera fila tiene que ser «estudio;abrevs;precio»")
        return plan
    seen: dict[str, tuple[int, str, int]] = {}
    for number, line in enumerate(lines[1:], start=2):
        cells = [*line, "", "", ""][:3]
        written, abrevs_raw, amount_raw = (c.strip() for c in cells)
        if not written and not abrevs_raw:
            continue
        abrevs = [a.strip() for a in abrevs_raw.split("+") if a.strip()]
        if not abrevs:
            plan.unmapped.append(written)
            continue
        amount = parse_amount(amount_raw)
        if amount is None:
            plan.problems.append(f"fila {number}: «{written}» precio «{amount_raw}» no se lee")
            continue
        missing = [a for a in abrevs if a not in catalog]
        if missing:
            plan.problems.append(
                f"fila {number}: «{written}» → {', '.join(missing)} no está en el catálogo"
            )
            continue
        key = prices_key(abrevs)
        if key in seen:
            other_number, other_written, other_amount = seen[key]
            if other_amount != amount:
                plan.problems.append(
                    f"fila {number}: «{written}» ${amount} y la fila {other_number} "
                    f"«{other_written}» ${other_amount} son el mismo estudio ({key})"
                )
            continue
        seen[key] = (number, written, amount)
        plan.rows.append((written, abrevs, amount))
    return plan


async def main(tenant_slug: str, path: Path, valid_from: date, source: str, dry_run: bool) -> None:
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
            catalog = {e.abrev for e in await PracticeRepository(session).list_by_slug(tenant_slug)}
            if not catalog:
                raise SystemExit(
                    f"{tenant_slug} has no practice catalog: run scripts.seed_practices"
                )
            plan = plan_prices(lines, catalog)
            if plan.problems:
                raise SystemExit(
                    f"{len(plan.problems)} problems, nothing written:\n  "
                    + "\n  ".join(plan.problems)
                )
            summary = (
                f"{len(plan.rows)} prices for {tenant_slug} valid from {valid_from}; "
                f"{len(plan.unmapped)} studies still to map, left out"
            )
            if dry_run:
                print(f"dry run, nothing written — {summary}")
                return
            await PracticePriceRepository(session).replace_all(
                tenant.id, plan.rows, valid_from=valid_from, source=source
            )
        print(f"loaded — {summary}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--tenant", required=True, help="the laboratory whose list this is")
    parser.add_argument("--file", type=Path, default=DEFAULT_FILE)
    parser.add_argument(
        "--valid-from", type=date.fromisoformat, required=True, help="the list's date, YYYY-MM-DD"
    )
    parser.add_argument("--source", help="the laboratory's file (default: the CSV's name)")
    parser.add_argument("--dry-run", action="store_true", help="check and count, write nothing")
    args = parser.parse_args()
    asyncio.run(
        main(args.tenant, args.file, args.valid_from, args.source or args.file.name, args.dry_run)
    )
