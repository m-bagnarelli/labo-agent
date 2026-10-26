"""What the coverage panel says about an insurer's LabWin code (2026-10-26).

A laboratory without LabWin's API (ADR 0100) never sends the code: reception
loads the order by hand. Its panel must not warn that orders with an insurer
lacking one are handed off — they are not. With the API the warning stays.
"""

from app.providers.knowledge import CoverageEntry
from app.services.coverage_admin import findings, labwin_status

NO_CODE = CoverageEntry(name="APRES")
OBRASOC = [{"Numero": "77", "Nombre": "BRISTOL"}]


def test_a_lab_without_the_api_gets_no_missing_code_warning():
    out = findings([], [NO_CODE], OBRASOC, needs_code=False)

    assert [f.code for f in out] == []
    assert labwin_status(NO_CODE, OBRASOC, needs_code=False) == "not_needed"


def test_a_lab_with_the_api_still_warns_about_a_missing_code():
    out = findings([], [NO_CODE], OBRASOC)

    assert [(f.level, f.code, f.name) for f in out] == [("warning", "missing_labwin_code", "APRES")]
    assert labwin_status(NO_CODE, OBRASOC) == "missing"
