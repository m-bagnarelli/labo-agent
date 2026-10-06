"""Import a LabWin «Listado de Nomenclador base» export into a tenant's
practice catalog (ADR 0071) — the same parsing and replace the panel import
does, for local dev and fresh environments.

    python -m scripts.seed_practices                       # labdemo, data/nomenclador_labdemo.csv
    python -m scripts.seed_practices --tenant labdemo --file path/to/export.csv

Replaces the tenant's whole catalog. Outside production, with the mock LabWin,
the catalog becomes the Nomen the bot matches against; an empty catalog keeps
the mock's own `data.json`.
"""

import argparse
import asyncio
from pathlib import Path

from sqlalchemy import select

from app.config import get_settings
from app.db import create_engine_and_sessionmaker
from app.models import Tenant
from app.repositories.practices import PracticeRepository
from app.services.coverage_import import read_csv, read_xlsx
from app.services.practice_catalog import (
    PRACTICE_HEADER_ALIASES,
    duplicate_abbreviations,
    parse_practice_rows,
)

DEFAULT_FILE = Path(__file__).resolve().parent.parent / "data" / "nomenclador_labdemo.csv"


async def main(tenant_slug: str, path: Path) -> None:
    data = path.read_bytes()
    if path.suffix.lower() == ".xlsx":
        rows, _ = read_xlsx(data, PRACTICE_HEADER_ALIASES, "abrev", "no «Abreviación» column")
    else:
        rows = read_csv(data)
    parsed = parse_practice_rows(rows)
    duplicates = duplicate_abbreviations(parsed.entries)
    if duplicates:
        raise SystemExit(f"duplicate abbreviations: {', '.join(duplicates)}")
    for issue in parsed.issues:
        print(f"row {issue.row} ({issue.name}): {issue.message}")
    settings = get_settings()
    engine, sessionmaker = create_engine_and_sessionmaker(settings.database_url)
    try:
        async with sessionmaker() as session, session.begin():
            tenant = (
                await session.execute(select(Tenant).where(Tenant.slug == tenant_slug))
            ).scalar_one_or_none()
            if tenant is None:
                raise SystemExit(f"no tenant {tenant_slug!r}: run scripts.seed_tenants first")
            repo = PracticeRepository(session)
            await repo.lock(tenant.id)
            await repo.replace_all(tenant.id, parsed.entries)
        print(
            f"imported {len(parsed.entries)} practices into {tenant_slug} "
            f"({parsed.retired} retired left out, {len(parsed.issues)} issues)"
        )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--tenant", default="labdemo")
    parser.add_argument("--file", type=Path, default=DEFAULT_FILE)
    args = parser.parse_args()
    asyncio.run(main(args.tenant, args.file))
