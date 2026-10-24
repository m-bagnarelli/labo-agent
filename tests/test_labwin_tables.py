"""No-API (preingreso) `GateTables` built from Postgres only (ADR 0100, S3).

Pure unit tests, no database: a laboratory without LabWin's API module gets its
gate tables entirely from Postgres (imported catalog as Nomen, ObraSoc
synthesized from the coverage config, Medicos empty) and never builds a LabWin
provider. A tenant with the API keeps today's provider path, including the
ADR 0071 guard that the catalog is the Nomen only for the mock.
"""

import pytest

from app.domain.tenant import Sede, Tenant
from app.providers.knowledge import CoverageEntry
from app.services.gates import match_obrasoc, obrasoc_from_coverage
from app.services.labwin_tables import LabwinTables, TablesUnavailable


def _const(value):
    async def _callback(_slug: str):
        return value

    return _callback


def _boom_provider(*_args, **_kwargs):
    raise AssertionError("a no-API tenant must not build a LabWin provider")


class FakeProvider:
    def __init__(self, tables: dict[str, list[dict]], *, mock: bool):
        self._tables = tables
        self._mock = mock
        self.calls: list[str] = []

    async def fetch_table(self, name: str) -> list[dict]:
        self.calls.append(name)
        return self._tables.get(name, [])

    async def is_mock(self) -> bool:
        return self._mock


# --- S3: the no-API branch builds GateTables from Postgres, no provider ----


async def test_no_api_builds_tables_from_postgres_without_provider() -> None:
    tenant = Tenant(id="lab", name="Lab", has_labwin_api=False)
    catalog = [{"Abreviatura": "GLU", "Nombre": "GLUCEMIA", "Codigo": "660101"}]
    coverage = [CoverageEntry(name="OSDE", acronym="OSDE", labwin_code="401")]
    tables = LabwinTables(
        {"lab": tenant},
        provider_factory=_boom_provider,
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


async def test_no_api_without_catalog_or_coverage_is_unavailable() -> None:
    # usable() requires nonempty Nomen and ObraSoc; with neither the read
    # raises and the caller derives (we do not weaken usable()).
    tenant = Tenant(id="lab", name="Lab", has_labwin_api=False)
    tables = LabwinTables(
        {"lab": tenant},
        provider_factory=_boom_provider,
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


# --- PRESERVE: the has-API provider path and ADR 0071 are unchanged --------


async def test_has_api_mock_catalog_replaces_nomen() -> None:
    tenant = Tenant(
        id="lab",
        name="Lab",
        sedes=[Sede(id="s", name="Sede", labwin_base_url="http://mock")],
    )
    provider = FakeProvider(
        {
            "Nomen": [{"Abreviatura": "OLD", "Nombre": "MOCK NOMEN"}],
            "ObraSoc": [{"Numero": "1", "Nombre": "PARTICULAR"}],
            "Medicos": [],
        },
        mock=True,
    )
    catalog = [{"Abreviatura": "GLU", "Nombre": "GLUCEMIA"}]
    tables = LabwinTables(
        {"lab": tenant},
        provider_factory=lambda _url, _token: provider,
        catalog_nomen=_const(catalog),
    )

    result = await tables.get("lab")

    assert result.nomen == catalog
    assert provider.calls == ["Nomen", "ObraSoc", "Medicos"]


async def test_has_api_real_labwin_keeps_its_nomen() -> None:
    # ADR 0071: a real LabWin (is_mock False) is never replaced by the catalog.
    tenant = Tenant(
        id="lab",
        name="Lab",
        sedes=[Sede(id="s", name="Sede", labwin_base_url="http://real")],
    )
    real_nomen = [{"Abreviatura": "OLD", "Nombre": "REAL NOMEN"}]
    provider = FakeProvider(
        {
            "Nomen": real_nomen,
            "ObraSoc": [{"Numero": "1", "Nombre": "PARTICULAR"}],
            "Medicos": [],
        },
        mock=False,
    )
    tables = LabwinTables(
        {"lab": tenant},
        provider_factory=lambda _url, _token: provider,
        catalog_nomen=_const([{"Abreviatura": "GLU", "Nombre": "GLUCEMIA"}]),
    )

    result = await tables.get("lab")

    assert result.nomen == real_nomen
