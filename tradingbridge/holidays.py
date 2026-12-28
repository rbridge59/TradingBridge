"""Bank holidays, worked out by rule so the list never runs out."""

from __future__ import annotations

from datetime import date, timedelta
from functools import cache


@cache
def england(year: int) -> frozenset[date]:
    """Bank holidays in England and Wales, when the London Stock Exchange is closed."""
    easter = easter_sunday(year)
    days = {
        easter - timedelta(days=2),  # Good Friday
        easter + timedelta(days=1),  # Easter Monday
        _monday_from(date(year, 5, 1)),  # early May
        _monday_from(date(year, 5, 25)),  # spring: the last Monday in May
        _monday_from(date(year, 8, 25)),  # summer: the last Monday in August
    }
    # One that falls at a weekend moves to the next working day that isn't a holiday already.
    for day in (date(year, 1, 1), date(year, 12, 25), date(year, 12, 26)):
        while day.weekday() >= 5 or day in days:
            day += timedelta(days=1)
        days.add(day)
    return frozenset(days)


CALENDARS = {"england": england}


def easter_sunday(year: int) -> date:
    """The Gregorian date of Easter (the "anonymous" algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d = (19 * a + b - b // 4 - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    e = (32 + 2 * (b % 4) + 2 * (c // 4) - d - c % 4) % 7
    f = d + e - 7 * ((a + 11 * d + 22 * e) // 451) + 114
    return date(year, f // 31, f % 31 + 1)


def _monday_from(day: date) -> date:
    return day + timedelta(days=-day.weekday() % 7)
