"""Fill the local demo database: catalog, coverage, prices, preparations and a
home-visit agenda for LAB DEMO, all invented (``data/demo``) but the catalog.

Run after the migrations and ``scripts.seed_tenants``. Running it again keeps
what is there. Refuses anything but ``ENVIRONMENT=local``.

    python -m scripts.seed_demo
"""

import asyncio
import sys
import uuid
from datetime import datetime
from pathlib import Path

from sqlalchemy import func, select

from app.config import get_settings
from app.db import create_engine_and_sessionmaker
from app.domain.agenda import DistanceBand, HomeVisit, Place
from app.models import Agenda, PracticePrice, StudyPreparation, Tenant
from app.services.order_date import ARGENTINA
from scripts import (
    seed_practice_aliases,
    seed_practice_prices,
    seed_practices,
    seed_study_preparations,
)

SLUG = "labdemo"
DEMO = Path(__file__).resolve().parent.parent / "data" / "demo"
HOME_VISIT = HomeVisit(
    origin=Place(
        written="Av. Corrientes 1000",
        locality="CABA",
        normalized="AV CORRIENTES 1000, Ciudad Autónoma de Buenos Aires",
        lat=-34.6037,
        lon=-58.3816,
        exact=True,
    ),
    sede_id="sede-centro",
    bands=[DistanceBand(up_to_km=5, amount=8000), DistanceBand(up_to_km=20, amount=20000)],
)


async def _count(sessionmaker, model, tenant_id) -> int:
    async with sessionmaker() as session:
        query = select(func.count()).select_from(model).where(model.tenant_id == tenant_id)
        return (await session.execute(query)).scalar_one()


async def main() -> None:
    settings = get_settings()
    if settings.environment != "local":
        raise SystemExit("seed_demo only runs with ENVIRONMENT=local")
    engine, sessionmaker = create_engine_and_sessionmaker(settings.database_url)
    try:
        async with sessionmaker() as session:
            tenant_id = (
                await session.execute(select(Tenant.id).where(Tenant.slug == SLUG))
            ).scalar_one()
        await seed_practices.main(SLUG, seed_practices.DEFAULT_FILE)
        await seed_practice_aliases.main(SLUG, seed_practice_aliases.DEFAULT_FILE, False)
        # Its own command line: it takes no arguments from Python.
        coverage = ["-m", "scripts.import_coverage", SLUG, "--json", str(DEMO / "coverage.json")]
        process = await asyncio.create_subprocess_exec(sys.executable, *coverage)
        if await process.wait():
            raise SystemExit("could not load the demo coverage")
        if not await _count(sessionmaker, PracticePrice, tenant_id):
            await seed_practice_prices.main(
                SLUG, DEMO / "prices.csv", datetime.now(ARGENTINA).date(), "demo", False
            )
        if not await _count(sessionmaker, StudyPreparation, tenant_id):
            await seed_study_preparations.main(SLUG, DEMO / "preparations.json", False)
        if not await _count(sessionmaker, Agenda, tenant_id):
            async with sessionmaker() as session, session.begin():
                session.add(
                    Agenda(
                        id=uuid.uuid4(),
                        tenant_id=tenant_id,
                        name="Domicilios",
                        kind="home_visit",
                        active=True,
                        slot_minutes=60,
                        notice_days=1,
                        window_days=7,
                        hours=[
                            {"weekday": day, "first": "07:00", "last": "10:00", "places": 2}
                            for day in range(6)
                        ],
                        patient_text="Hacemos domicilios de lunes a sábados de 7 a 11.",
                        home_visit=HOME_VISIT.model_dump(mode="json"),
                    )
                )
        print("demo data ready")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
