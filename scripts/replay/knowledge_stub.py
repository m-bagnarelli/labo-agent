"""Offline stand-in for `KnowledgeProvider` (coverage + studies).

Coverage lives on a client-maintained Google Sheet — unreachable from this
VM (no service-account credentials in a Cloud Agent environment) and, more
to the point, not something a replay run should depend on: a coverage cell
edited after the fact would make yesterday's replay unreproducible today.
`FixtureCoverage` is a small, versioned, in-repo stand-in instead — clearly
not the real curated text (see the `"fixture data, not the real sheet"` note
folded into every entry's `conditions_text`).

Studies are different: `data/studies_mock.csv` already *is* the project's
local, in-repo knowledge base (see `data/README.md`) — read straight off
disk by `KnowledgeProvider` itself when `studies_sheet_id` is empty, no
Sheets call involved. Reusing the real class for that one method means
`_after_dni`'s preparation lookup runs through the exact same code Phase 5
will still use once coverage moves off Sheets.
"""

from __future__ import annotations

import json
from pathlib import Path

from app.providers.knowledge import CoverageEntry, KnowledgeProvider, StudyEntry

_DEFAULT_COVERAGE_PATH = Path(__file__).parent / "fixtures" / "knowledge_coverage.json"
_STUDIES_CSV_PATH = Path(__file__).resolve().parents[2] / "data" / "studies_mock.csv"


class FixtureKnowledgeProvider:
    """Coverage from a local JSON fixture; studies delegated to the real
    `KnowledgeProvider` reading `data/studies_mock.csv` (no network either
    way)."""

    def __init__(self, coverage_path: Path | None = None):
        raw = json.loads((coverage_path or _DEFAULT_COVERAGE_PATH).read_text(encoding="utf-8"))
        self._coverage = [CoverageEntry.model_validate(entry) for entry in raw]
        self._studies = KnowledgeProvider(
            service_account_info=None,
            coverage_sheet_id="",
            studies_sheet_id="",
            studies_file_path=_STUDIES_CSV_PATH,
        )

    async def list_insurers(self) -> list[str]:
        return [entry.name for entry in self._coverage]

    async def list_coverage(self) -> list[CoverageEntry]:
        return list(self._coverage)

    async def get_coverage(self, insurer_query: str) -> CoverageEntry | None:
        from app.providers.knowledge import normalize

        query = normalize(insurer_query)
        for entry in self._coverage:
            if query == normalize(entry.name) or (
                entry.acronym and query == normalize(entry.acronym)
            ):
                return entry
        return None

    async def get_study(self, name: str) -> StudyEntry | None:
        return await self._studies.get_study(name)
