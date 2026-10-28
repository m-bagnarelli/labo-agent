"""Load a laboratory's first preparation texts (ADR 0108) from a JSON file into
`study_preparations`. Texts are each laboratory's own: `--tenant` is required.

Only a laboratory with no preparations yet: once it has some, the database is
the source of truth and an admin keeps them in «Configuración →
Preparaciones». A laboratory that has any is refused with nothing written,
dry run included, so a reload can never undo what was edited in the panel.

    python -m scripts.seed_study_preparations --tenant dralorenzatti
    python -m scripts.seed_study_preparations --tenant dralorenzatti --dry-run

The file is a list of objects: `title`, `body` (quoted to the patient as
written) and `abrevs` (catalog abbreviations, exact case). A preparation with
no abbreviations is pending: loaded, shown in the panel, never sent. Other
keys are ignored (the data file keeps a note on each gap there).

Nothing is written unless every row checks out: a title and a body, no two
titles the same once normalized, each abbreviation in the laboratory's
catalog, and no abbreviation in two preparations.
"""

import argparse
import asyncio
import json
from pathlib import Path

from sqlalchemy import select

from app.config import get_settings
from app.db import create_engine_and_sessionmaker
from app.models import StudyPreparation, Tenant
from app.providers.knowledge import normalize
from app.repositories.practices import PracticeRepository
from app.repositories.study_preparations import StudyPreparationRepository
from app.services.study_preparation import plan_preparations

DEFAULT_FILE = (
    Path(__file__).resolve().parent.parent / "data" / "study_preparations_dralorenzatti.json"
)


async def main(tenant_slug: str, path: Path, dry_run: bool) -> None:
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"cannot read {path}: {exc}") from exc
    if not isinstance(items, list):
        raise SystemExit(f"{path}: expected a list of preparations")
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
            repo = StudyPreparationRepository(session)
            await repo.lock(tenant.id)
            current = await repo.count(tenant.id)
            if current:
                raise SystemExit(
                    f"{tenant_slug} already has {current} preparations, nothing written: "
                    "changes are made in «Configuración → Preparaciones» (ADR 0108)"
                )
            plan = plan_preparations(items, catalog)
            if plan.problems:
                raise SystemExit(
                    f"{len(plan.problems)} problems, nothing written:\n  "
                    + "\n  ".join(plan.problems)
                )
            summary = (
                f"{len(plan.rows)} preparations for {tenant_slug}: "
                f"{len(plan.rows) - len(plan.pending)} with practices, "
                f"{len(plan.pending)} pending (never sent)"
            )
            if dry_run:
                print(f"dry run, nothing written — {summary}")
                return
            session.add_all(
                StudyPreparation(
                    tenant_id=tenant.id,
                    title=title,
                    title_key=normalize(title),
                    body=body,
                    abbreviations=abrevs,
                )
                for title, body, abrevs in plan.rows
            )
        print(f"loaded — {summary}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--tenant", required=True, help="the laboratory whose texts these are")
    parser.add_argument("--file", type=Path, default=DEFAULT_FILE)
    parser.add_argument("--dry-run", action="store_true", help="check and count, write nothing")
    args = parser.parse_args()
    asyncio.run(main(args.tenant, args.file, args.dry_run))
