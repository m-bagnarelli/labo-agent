"""KnowledgeProvider unit tests: TTL cache behaviour, refusal to serve stale
data (KnowledgeUnavailable), normalized lookups and sheet parsing. The Sheets
API is mocked with httpx.MockTransport — no network, no Google credentials."""

import httpx
import pytest

from app.providers.knowledge import (
    CoverageEntry,
    KnowledgeProvider,
    KnowledgeUnavailable,
    normalize,
)

# Header row copied verbatim from the client's real sheet (2026-08-08),
# including the "aututorización" typo — the alias table must tolerate it.
COVERAGE_VALUES = [
    [
        "",
        "Código Mutual",
        "Código LabWin",
        "Nombre",
        "Sigla",
        "Condiciones de atención",
        "Requiere aututorización",
        "Vencimiento de la orden en días",
        "Acepta la orden por foto",
    ],
    [
        "Cobertura",
        "12",
        "OSEC",
        "Obra Social de Empleados de Comercio",
        "OSECAC",
        "Presentar credencial y DNI. Coseguro $500.",
        "SI",
        "30",
        "SI",
    ],
    ["Cobertura", "45", "", "Swiss Medical", "SM", "Orden con firma del médico.", "NO", "60", "SI"],
    ["", "", "", "", "", "fila vacía que se ignora", "", "", ""],
]

STUDIES_VALUES = [
    ["labwin_abbreviation", "alternative_names", "preanalytic_requirements", "required_data"],
    ["GLU", "glucemia, glucosa", "Ayuno de 8 horas", "peso"],
    ["TSH", "tirotrofina", "", ""],
]


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def make_provider(handler, clock=None) -> KnowledgeProvider:
    transport = httpx.MockTransport(handler)
    return KnowledgeProvider(
        service_account_info={"fake": "sa"},
        coverage_sheet_id="cov-sheet",
        studies_sheet_id="stu-sheet",
        ttl_seconds=300,
        client=httpx.AsyncClient(transport=transport),
        token_provider=lambda: "fake-token",
        clock=clock or FakeClock(),
    )


def sheets_handler(counter: dict, fail: dict | None = None):
    """Handler serving both sheets; `counter` tracks fetches per sheet and
    `fail` (mutable) can switch a sheet to 503."""
    if fail is None:
        fail = {}

    def handler(request: httpx.Request) -> httpx.Response:
        sheet = "coverage" if "cov-sheet" in str(request.url) else "studies"
        counter[sheet] = counter.get(sheet, 0) + 1
        if fail.get(sheet):
            return httpx.Response(503, json={"error": "backend error"})
        values = COVERAGE_VALUES if sheet == "coverage" else STUDIES_VALUES
        return httpx.Response(200, json={"values": values})

    return handler


async def test_lookup_by_name_and_acronym_normalized():
    provider = make_provider(sheets_handler({}))

    by_acronym = await provider.get_coverage("osecac")
    assert isinstance(by_acronym, CoverageEntry)
    assert by_acronym.conditions_text == "Presentar credencial y DNI. Coseguro $500."
    assert by_acronym.requires_authorization is True
    assert by_acronym.order_validity_days == 30
    assert by_acronym.labwin_code == "OSEC"

    # Accents and case are irrelevant; unknown insurers return None.
    assert await provider.get_coverage("SWISS MÉDICAL") is not None
    assert await provider.get_coverage("Galeno") is None
    assert await provider.get_coverage("") is None


async def test_list_insurers_returns_names_in_sheet_order():
    provider = make_provider(sheets_handler({}))
    assert await provider.list_insurers() == [
        "Obra Social de Empleados de Comercio",
        "Swiss Medical",
    ]


async def test_cache_hit_within_ttl_and_refetch_after_expiry():
    counter: dict = {}
    clock = FakeClock()
    provider = make_provider(sheets_handler(counter), clock=clock)

    await provider.list_insurers()
    await provider.get_coverage("SM")
    assert counter["coverage"] == 1  # second call served from cache

    clock.now += 301  # TTL expired
    await provider.list_insurers()
    assert counter["coverage"] == 2


async def test_unavailable_when_fetch_fails_and_cache_expired():
    counter: dict = {}
    fail: dict = {}
    clock = FakeClock()
    provider = make_provider(sheets_handler(counter, fail), clock=clock)

    await provider.list_insurers()  # warm cache
    fail["coverage"] = True

    # Within TTL the cache still serves.
    assert await provider.get_coverage("SM") is not None

    clock.now += 301
    with pytest.raises(KnowledgeUnavailable):
        await provider.list_insurers()


async def test_unavailable_when_never_fetched_and_sheets_down():
    provider = make_provider(sheets_handler({}, {"coverage": True, "studies": True}))
    with pytest.raises(KnowledgeUnavailable):
        await provider.get_coverage("OSECAC")


async def test_studies_lookup_by_abbreviation_and_alias():
    provider = make_provider(sheets_handler({}))

    by_abbr = await provider.get_study("glu")
    assert by_abbr is not None
    assert by_abbr.preanalytic_requirements == "Ayuno de 8 horas"

    by_alias = await provider.get_study("Glucemia")
    assert by_alias is not None
    assert by_alias.labwin_abbreviation == "GLU"

    assert await provider.get_study("hemograma") is None


async def test_missing_key_column_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"values": [["columna rara"], ["dato"]]})

    provider = make_provider(handler)
    with pytest.raises(KnowledgeUnavailable):
        await provider.list_insurers()


async def test_studies_from_local_csv_when_no_sheet_configured():
    from pathlib import Path

    provider = KnowledgeProvider(
        service_account_info=None,
        coverage_sheet_id="",
        studies_sheet_id="",
        studies_file_path=Path("data/studies_mock.csv"),
    )
    study = await provider.get_study("glucemia")
    assert study is not None
    assert study.labwin_abbreviation == "GLU"
    assert "Ayuno" in study.preanalytic_requirements

    with pytest.raises(KnowledgeUnavailable):
        await KnowledgeProvider(
            service_account_info=None,
            coverage_sheet_id="",
            studies_sheet_id="",
            studies_file_path=Path("data/nonexistent.csv"),
        ).get_study("glucemia")


def test_normalize_strips_accents_case_and_spaces():
    assert normalize("  Swiss  MÉDICAL ") == "swiss medical"
    assert normalize("Sí") == "si"


# -- tolerant coverage lookup (ADR 0008) ---------------------------------------

# Reproduces the real sheet's PAMI row (2026-08-08): the curated name is longer
# than what patients type, so "PAMI" must still resolve to it.
PAMI_LIKE_VALUES = [
    COVERAGE_VALUES[0],
    [
        "",
        "2729",
        "",
        "PAMI UGL X - XXXVII",
        "PAMI UGL X - XXXVII",
        "Cobertura completa. Orden electronica.",
        "NO",
        "150",
        "NO",
    ],
]

# Two entries sharing a prefix: a short query must stay unresolved rather than
# guessing which plan the patient meant.
SCIS_LIKE_VALUES = [
    COVERAGE_VALUES[0],
    ["", "1", "", "SCIS S.A - PLANES SC 500", "SCIS CONURBANO", "c1", "SI", "30", "SI"],
    ["", "2", "", "SCIS S.A - PLANES SC 600", "SCIS CONURBANO", "c2", "SI", "30", "SI"],
]


def values_handler(coverage_values, studies_values):
    def handler(request: httpx.Request) -> httpx.Response:
        sheet = "coverage" if "cov-sheet" in str(request.url) else "studies"
        values = coverage_values if sheet == "coverage" else studies_values
        return httpx.Response(200, json={"values": values})

    return handler


async def test_tolerant_lookup_resolves_short_name_to_curated_entry():
    provider = make_provider(values_handler(PAMI_LIKE_VALUES, STUDIES_VALUES))

    entry = await provider.get_coverage("PAMI")
    assert entry is not None
    assert entry.name == "PAMI UGL X - XXXVII"
    assert "Cobertura completa" in entry.conditions_text

    # Exact match still wins; an unknown short query still fails.
    assert await provider.get_coverage("pami ugl x - xxxvii") is entry
    assert await provider.get_coverage("ZZ") is None
    assert await provider.get_coverage("") is None


async def test_tolerant_lookup_ambiguous_prefix_returns_none():
    provider = make_provider(values_handler(SCIS_LIKE_VALUES, STUDIES_VALUES))
    # "scis" is a prefix of both names: ambiguous → None, never a guess.
    assert await provider.get_coverage("SCIS") is None
