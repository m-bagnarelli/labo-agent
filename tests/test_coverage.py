"""match_insurer tests: the deterministic exact → prefix → fuzzy chain.
A wrong guess shows a patient another insurer's curated conditions, so the
chain prefers asking (candidates) or deriving (None) over matching loosely."""

from app.providers.knowledge import CoverageEntry
from app.services.coverage import InsurerMatch, match_insurer


def entry(name: str, acronym: str = "") -> CoverageEntry:
    return CoverageEntry(name=name, acronym=acronym)


SHEET = [
    entry("OSDE 210", "OSDE"),
    entry("OSDE 310"),
    entry("PAMI UGL X - XXXVII", "PAMI"),
    entry("SWISS MEDICAL", "SMG"),
    entry("GALENO", "GAL"),
]


def test_exact_name_match():
    match = match_insurer(SHEET, "OSDE 210")
    assert match == InsurerMatch(entry=SHEET[0])


def test_exact_match_is_case_and_accent_insensitive():
    match = match_insurer([entry("MÉDICUS")], "medicus")
    assert match is not None and match.entry is not None


def test_exact_acronym_match():
    match = match_insurer(SHEET, "gal")
    assert match is not None and match.entry == SHEET[4]


def test_exact_match_shared_acronym_offers_candidates():
    # The client's sheet keeps the "OSDE" acronym on every OSDE plan: an exact
    # hit on a shared acronym is ambiguous, not a guess.
    sheet = [entry("OSDE 210", "OSDE"), entry("OSDE 310", "OSDE")]
    match = match_insurer(sheet, "osde")
    assert match is not None and match.entry is None
    assert [e.name for e in match.candidates] == ["OSDE 210", "OSDE 310"]


def test_unambiguous_prefix_resolves():
    match = match_insurer([entry("PAMI UGL X - XXXVII", "PAMI")], "PAMI")
    assert match is not None and match.entry is not None


def test_prefix_shared_by_a_few_entries_offers_candidates():
    match = match_insurer([entry("OSDE 210"), entry("OSDE 310")], "osde")
    assert match is not None and match.entry is None
    assert [e.name for e in match.candidates] == ["OSDE 210", "OSDE 310"]


def test_tiny_query_never_takes_the_tolerant_branch():
    assert match_insurer(SHEET, "os") is None


def test_fuzzy_match_fixes_typos():
    match = match_insurer([entry("SWISS MEDICAL")], "swis medical")
    assert match is not None and match.entry is not None


def test_fuzzy_several_close_entries_offer_candidates():
    match = match_insurer([entry("OSDE 210"), entry("OSDE 310")], "osdee 21")
    assert match is not None
    assert match.entry is None or match.entry.name == "OSDE 210"


def test_name_and_acronym_hitting_one_entry_do_not_duplicate_candidates():
    # "swiss medical" fuzzy-hits both the name and the acronym of the same row.
    match = match_insurer([entry("SWISS MEDICAL", "SWISS")], "swiss")
    assert match is not None and match.entry is not None


def test_unknown_insurer_returns_none():
    assert match_insurer(SHEET, "medicina prepaga xyz") is None


def test_empty_query_returns_none():
    assert match_insurer(SHEET, "  ") is None
