"""The order's date, read conservatively for the validity check (ADR 0104).

`OrderExtraction.order_date` is what vision read, «tal como figura». A wrong
reading must never turn a valid order away, so only a full day/month/year in
the past counts: no year, an impossible day, a future date or two different
dates read nothing, and the check is skipped. Argentine orders write the day
first.
"""

import re
from datetime import date, datetime, timedelta, timezone

from app.providers.knowledge import normalize

# Argentina has no DST: a fixed offset avoids depending on tzdata.
ARGENTINA = timezone(timedelta(hours=-3))

_MONTHS = {
    "ene": 1,
    "feb": 2,
    "mar": 3,
    "abr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "ago": 8,
    "sep": 9,
    "set": 9,
    "oct": 10,
    "nov": 11,
    "dic": 12,
}

_NUMERIC = re.compile(r"(?<!\d)(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4}|\d{2})(?!\d)")
_WORDS = re.compile(
    r"(?<!\d)(\d{1,2})\s*(?:°|º|o(?![a-z]))?\s*(?:de\s+)?([a-z]{3,})\.?\s*(?:de\s+|del\s+)?(\d{4}|\d{2})(?!\d)"
)


def local_date(moment: datetime) -> date:
    """The calendar day in Argentina at `moment`."""
    return moment.astimezone(ARGENTINA).date()


def parse_order_date(text: str | None, today: date) -> date | None:
    """The one date `text` states, or None when it does not state exactly one
    full past date."""
    if not text:
        return None
    norm = normalize(text)
    found: set[date] = set()
    for day, month, year in _NUMERIC.findall(norm):
        found.add(_date(day, int(month), year))
    for day, word, year in _WORDS.findall(norm):
        month = _MONTHS.get(word[:3])
        if month is not None:
            found.add(_date(day, month, year))
    found.discard(None)
    if len(found) != 1:
        return None
    (only,) = found
    return only if only <= today else None


def _date(day: str, month: int, year: str) -> date | None:
    full = int(year) + 2000 if len(year) == 2 else int(year)
    try:
        return date(full, month, int(day))
    except ValueError:
        return None
