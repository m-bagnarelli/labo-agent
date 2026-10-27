"""Import a tenant's coverage list into Postgres (ADR 0067).

    python -m scripts.import_coverage labdemo                  # from COVERAGE_SHEET_ID
    python -m scripts.import_coverage labdemo --json rows.json # list of CoverageEntry dicts
    python -m scripts.import_coverage dralorenzatti --from-tenant labdemo  # copy another tenant's list
    python -m scripts.import_coverage labdemo --dry-run        # show the diff, write nothing

The sheet is parsed by the same parser the panel import uses, so the list is
exactly what the sheet says. The import replaces the whole list and records a
`migration` revision. What the source does not carry stays as the panel left it:
the charges always, the notice unless a row brings one (ADR 0106); a copy from
another tenant carries everything. Until a tenant has one, the bot has no coverage for it
(it asks or hands off).
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path

import httpx

from app.config import get_settings
from app.db import create_engine_and_sessionmaker
from app.providers.knowledge import CoverageEntry, KnowledgeProvider
from app.repositories.coverage import CoverageRepository, DuplicateInsurer
from app.repositories.tenants import TenantRepository
from app.services.coverage_import import combine, script_present_fields


class _DryRun(Exception):
    pass


async def _entries_from_sheet(settings) -> list[CoverageEntry]:
    info = settings.load_google_service_account_info()
    if info is None or not settings.coverage_sheet_id:
        sys.exit("COVERAGE_SHEET_ID and the Google service account must be configured")
    async with httpx.AsyncClient(timeout=10.0) as client:
        provider = KnowledgeProvider(
            service_account_info=info,
            coverage_sheet_id=settings.coverage_sheet_id,
            client=client,
        )
        return await provider.list_coverage()


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("tenant", help="tenant slug, e.g. labdemo")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--json", type=Path, help="read entries from a JSON file instead")
    source.add_argument(
        "--from-tenant",
        metavar="SLUG",
        help="copy another tenant's current list (same laboratory under two slugs, ADR 0089)",
    )
    parser.add_argument("--dry-run", action="store_true", help="print the diff, write nothing")
    args = parser.parse_args()

    settings = get_settings()
    engine, sessionmaker = create_engine_and_sessionmaker(settings.database_url)
    if args.json:
        raw = json.loads(args.json.read_text(encoding="utf-8"))
        entries = [CoverageEntry(**row) for row in raw]
        present = script_present_fields(entries, raw)
    elif args.from_tenant:
        async with sessionmaker() as session:
            entries = await CoverageRepository(session).list_entries_by_slug(args.from_tenant)
        present = set(CoverageEntry.model_fields)
    else:
        entries = await _entries_from_sheet(settings)
        present = script_present_fields(entries, None)
    if not entries:
        await engine.dispose()
        sys.exit("no entries read; refusing to import an empty list")

    try:
        async with sessionmaker() as session, session.begin():
            tenant = await TenantRepository(session).get_by_slug(args.tenant)
            if tenant is None:
                sys.exit(f"unknown tenant {args.tenant} (run scripts.seed_tenants first)")
            repo = CoverageRepository(session)
            entries = combine(await repo.list_entries(tenant.id), entries, present, "replace")
            try:
                revision = await repo.save(tenant.id, entries, source="migration")
            except DuplicateInsurer as exc:
                sys.exit(f"refusing: names repeat once normalized: {exc.names}")
            summary = revision.summary
            print(
                f"{args.tenant}: {len(entries)} insurers — "
                f"{len(summary['added'])} added, {len(summary['changed'])} changed, "
                f"{len(summary['removed'])} removed"
            )
            for kind in ("added", "changed", "removed"):
                for name in summary[kind]:
                    print(f"  {kind:8} {name}")
            missing_code = [e.name for e in entries if not e.obrasoc_code]
            if missing_code:
                print(f"warning: {len(missing_code)} without labwin_code (orders will derive)")
            if args.dry_run:
                raise _DryRun
            print(f"revision {revision.id} written")
    except _DryRun:
        print("dry run: nothing written")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
