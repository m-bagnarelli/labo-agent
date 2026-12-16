"""`GateTables` built from Postgres only (ADR 0100, every laboratory since ADR 0109).

Pure unit tests, no database: a laboratory's gate tables come entirely from
Postgres (imported catalog as Nomen, ObraSoc synthesized from the coverage
config, Medicos empty).
"""

import pytest

from app.domain.tenant import Tenant
from app.providers.knowledge import CoverageEntry
from app.services.gates import match_obrasoc, obrasoc_from_coverage
from app.services.labwin_tables import LabwinTables, TablesUnavailable


def _const(value):
    async def _callback(_slug: str):
        return value

    return _callback


# --- S3: GateTables come from Postgres ------------------------------------


async def test_tables_are_built_from_postgres() -> None:
    tenant = Tenant(id="lab", name="Lab")
    catalog = [{"Abreviatura": "GLU", "Nombre": "GLUCEMIA", "Codigo": "660101"}]
    coverage = [CoverageEntry(name="OSDE", acronym="OSDE", labwin_code="401")]
    tables = LabwinTables(
        {"lab": tenant},
        catalog_nomen=_const(catalog),
        coverage_obrasoc=_const(obrasoc_from_coverage(coverage)),
    )

    result = await tables.get("lab")

    assert result.nomen == catalog
    assert result.medicos == []
    assert result.usable()
    row, status = match_obrasoc(coverage[0], result.obrasoc)
    assert status == "matched"
    assert row["Numero"] == "401"


async def test_without_catalog_or_coverage_the_tables_are_unavailable() -> None:
    # usable() requires nonempty Nomen and ObraSoc; with neither the read
    # raises and the caller derives (we do not weaken usable()).
    tenant = Tenant(id="lab", name="Lab")
    tables = LabwinTables(
        {"lab": tenant},
        catalog_nomen=_const([]),
        coverage_obrasoc=_const([]),
    )

    with pytest.raises(TablesUnavailable):
        await tables.get("lab")


# --- S3: ObraSoc synthesis produces rows match_obrasoc resolves ------------


def test_obrasoc_from_coverage_rows_match() -> None:
    entries = [
        CoverageEntry(name="OSDE", acronym="OSDE", labwin_code="401"),
        CoverageEntry(name="IOMA", mutual_code="23"),  # falls back to mutual_code
        CoverageEntry(name="PARTICULAR"),  # no code: kept for the particular path
    ]

    rows = obrasoc_from_coverage(entries)

    osde = next(r for r in rows if r["Nombre"] == "OSDE")
    assert osde["Numero"] == "401"
    row, status = match_obrasoc(entries[0], rows)
    assert status == "matched" and row is osde
    # obrasoc_code falls back to the mutual_code column (ADR 0023/0067).
    _, ioma_status = match_obrasoc(entries[1], rows)
    assert ioma_status == "matched"
    # PARTICULAR keeps its name so the particular-by-name lookup still works.
    part = next(r for r in rows if r["Nombre"] == "PARTICULAR")
    assert part["Nombre"] == "PARTICULAR"
