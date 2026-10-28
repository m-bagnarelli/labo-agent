"""When a patient can come for their studies, and when results are ready (ADR 0074).

The laboratory's catalog (ADR 0071) says which weekdays each practice is done
and how many working days its result takes. Crossed with a sede's curated
hours (AGENTS.md principle 4: the hours of each day come from the sede's own
string, `hours_clause_for_day` / `hours_span`), it answers:

- the days every study shares that the sede opens — said only when that is
  fewer days than the sede opens; otherwise the sede's hours stand as they are;
- with no shared day, each study's own days;
- results in the longest turnaround of the order, said only when every
  practice has one (0 = not known).

A practice the catalog does not know, or one with no days, says nothing
about days; nothing here ever invents a schedule.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.services.opening_hours import hours_clause_for_day, hours_span, present_opening_hours

# Monday first, as LabWin's codes and Python's weekday().
_DAY_NAMES = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")


@dataclass(frozen=True)
class StudyTiming:
    name: str
    # Weekdays from the catalog; empty = not known.
    days: tuple[int, ...] = ()
    # Working days; 0 = not known.
    turnaround: int = 0


@dataclass(frozen=True)
class Visit:
    # The shared days with their hours, when they narrow the sede's hours.
    days: str | None = None
    # (study, its days with hours) when the studies share no day.
    per_study: list[tuple[str, str]] = field(default_factory=list)
    # Working days until every result is ready, when every practice says.
    results_days: int | None = None

    @property
    def says_days(self) -> bool:
        return bool(self.days or self.per_study)


def timings(
    practices: list[tuple[str, str | None]], catalog: dict[str, tuple[tuple[int, ...], int]]
) -> list[StudyTiming]:
    """(name, abbreviation) → what the catalog says about each."""
    out: list[StudyTiming] = []
    for name, abbreviation in practices:
        days, turnaround = catalog.get((abbreviation or "").strip(), ((), 0))
        out.append(StudyTiming(name=name, days=tuple(days), turnaround=turnaround))
    return out


def visit(opening_hours: str, studies: list[StudyTiming]) -> Visit:
    open_days = _open_days(opening_hours)
    results = (
        max(s.turnaround for s in studies)
        if studies and all(s.turnaround > 0 for s in studies)
        else None
    )
    known = [s for s in studies if s.days]
    if not known or not open_days:
        return Visit(results_days=results)
    common = set(open_days).intersection(*(set(s.days) for s in known))
    if common == set(open_days):
        return Visit(results_days=results)
    if common:
        return Visit(days=_describe(sorted(common), open_days), results_days=results)
    # A study of several practices («Urocultivo», ADR 0081) is listed once,
    # on the days all of them are done.
    merged: dict[str, set[int]] = {}
    for s in known:
        merged[s.name] = merged[s.name] & set(s.days) if s.name in merged else set(s.days)
    per_study = [
        (
            name,
            _describe(sorted(days & set(open_days)), open_days)
            or "consultá en el mostrador qué día",
        )
        for name, days in merged.items()
    ]
    return Visit(per_study=per_study, results_days=results)


def results_text(days: int) -> str:
    return f"en {days} día hábil" if days == 1 else f"en {days} días hábiles"


def _open_days(opening_hours: str) -> dict[int, str]:
    """Weekday → the hours span the sede's own string gives that day."""
    out: dict[int, str] = {}
    for day, name in enumerate(_DAY_NAMES):
        clause = hours_clause_for_day(opening_hours or "", name)
        if clause is not None:
            out[day] = hours_span(clause)
    return out


def _describe(days: list[int], open_days: dict[int, str]) -> str | None:
    """«Lunes, miércoles y viernes de 7:30 am a 11:30 am, sábado de …»:
    days grouped by the hours the sede gives them, consecutive runs of three
    or more as a range."""
    if not days:
        return None
    by_span: dict[str, list[int]] = {}
    for day in days:
        by_span.setdefault(open_days[day], []).append(day)
    parts = []
    for span, span_days in by_span.items():
        runs = _runs(span_days)
        named = [_run_text(run) for run in runs]
        listed = named[0] if len(named) == 1 else f"{', '.join(named[:-1])} y {named[-1]}"
        parts.append(f"{listed} {span}".strip())
    return present_opening_hours(", ".join(parts))


def _runs(days: list[int]) -> list[list[int]]:
    runs: list[list[int]] = []
    for day in days:
        if runs and day == runs[-1][-1] + 1:
            runs[-1].append(day)
        else:
            runs.append([day])
    # Two consecutive days read better as «lunes y martes» than as a range.
    out: list[list[int]] = []
    for run in runs:
        out.extend([[d] for d in run] if len(run) == 2 else [run])
    return out


def _run_text(run: list[int]) -> str:
    if len(run) >= 3:
        return f"{_DAY_NAMES[run[0]]} a {_DAY_NAMES[run[-1]]}"
    return _DAY_NAMES[run[0]]
