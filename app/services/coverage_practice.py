"""Practice-scoped coverage FAQ: deterministic read of curated conditions_text.

Given a matched insurer row and a Nomen-resolved practice, decides whether the
sheet says full coverage, a conditioned line, or nothing interpretable. The LLM
never phrases a coverage verdict on its own (AGENTS.md principle 1): the desk's
`lookup_coverage` tool returns this verdict and code quotes the excerpt.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum

from app.providers.knowledge import CoverageEntry, normalize
from app.services.validators import MatchedPractice

_FULL_COVERAGE_MARKERS = (
    "cobertura completa",
    "cobertura total",
)

_CONDITIONED_HEADER_RE = re.compile(
    r"(?:"
    r"siguientes\s+pr[aá]cticas"
    r"|pr[aá]cticas\s+(?:se\s+)?(?:encuentran\s+)?condicionad"
    r"|se\s+encuentran\s+condicionad"
    r")",
    re.IGNORECASE,
)

_LIST_ITEM_RE = re.compile(r"^[-*•]\s*(.+)$")
_NUMBERED_ITEM_RE = re.compile(r"^\d+[\.)]\s*(.+)$")


class PracticeCoverageVerdict(StrEnum):
    COVERED = "covered"
    CONDITIONED = "conditioned"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class PracticeCoverageResult:
    verdict: PracticeCoverageVerdict
    excerpt: str | None = None


def evaluate_practice_coverage(
    entry: CoverageEntry,
    practice: MatchedPractice,
) -> PracticeCoverageResult:
    """Read one insurer row for one matched practice. Fail closed to unknown."""
    text = (entry.conditions_text or "").strip()
    if not text:
        return PracticeCoverageResult(PracticeCoverageVerdict.UNKNOWN)

    preamble, conditioned_section = _split_conditioned_section(text)
    conditioned_lines = (
        _extract_conditioned_lines(conditioned_section) if conditioned_section else []
    )
    aliases = _practice_aliases(practice)

    for line in conditioned_lines:
        if _line_matches_practice(line, aliases):
            return PracticeCoverageResult(
                PracticeCoverageVerdict.CONDITIONED,
                excerpt=line.strip(),
            )

    if _declares_full_coverage(preamble) or (
        not conditioned_lines and _declares_full_coverage(text)
    ):
        return PracticeCoverageResult(PracticeCoverageVerdict.COVERED)

    return PracticeCoverageResult(PracticeCoverageVerdict.UNKNOWN)


def _practice_aliases(practice: MatchedPractice) -> list[str]:
    aliases: list[str] = []
    if practice.as_written.strip():
        aliases.append(practice.as_written.strip())
    if practice.name and practice.name.strip():
        aliases.append(practice.name.strip())
    if practice.abbreviation and practice.abbreviation.strip():
        aliases.append(practice.abbreviation.strip())
    return aliases


def _declares_full_coverage(text: str) -> bool:
    norm = normalize(text)
    return any(marker in norm for marker in _FULL_COVERAGE_MARKERS)


def _split_conditioned_section(text: str) -> tuple[str, str | None]:
    match = _CONDITIONED_HEADER_RE.search(text)
    if match is None:
        return text, None
    preamble = text[: match.start()].strip()
    body = text[match.end() :].strip()
    body = re.sub(r"^[:\s\-–—]+", "", body, count=1).strip()
    return preamble, body or None


def _extract_conditioned_lines(section: str) -> list[str]:
    lines: list[str] = []
    for raw_line in section.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        item = _LIST_ITEM_RE.match(line) or _NUMBERED_ITEM_RE.match(line)
        if item:
            lines.append(item.group(1).strip())
            continue
        if lines or ":" in line:
            lines.append(line)
    return lines


def _line_matches_practice(line: str, aliases: list[str]) -> bool:
    norm_line = normalize(line)
    for alias in aliases:
        norm_alias = normalize(alias)
        if not norm_alias:
            continue
        if norm_line == norm_alias:
            return True
        if norm_line.startswith(norm_alias):
            rest = norm_line[len(norm_alias) :].lstrip()
            if not rest or rest[0] in ":-–—.":
                return True
    return False
