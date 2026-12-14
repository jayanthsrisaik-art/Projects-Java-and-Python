"""US retail trading events used for dimension flags and the synthetic sales model."""

from __future__ import annotations

from datetime import date, timedelta
from functools import lru_cache


def easter_sunday(year: int) -> date:
    """Gregorian Easter (anonymous Gregorian / Meeus-Jones-Butcher algorithm)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    month, day = divmod(h + l_ - 7 * m + 114, 31)
    return date(year, month, day + 1)


def nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def last_weekday(year: int, month: int, weekday: int) -> date:
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    last = nxt - timedelta(days=1)
    return last - timedelta(days=(last.weekday() - weekday) % 7)


@lru_cache(maxsize=256)
def retail_events(year: int) -> dict[date, str]:
    thanksgiving = nth_weekday(year, 11, 3, 4)
    easter = easter_sunday(year)
    return {
        date(year, 1, 1): "new_years_day",
        easter - timedelta(days=1): "easter_saturday",
        easter: "easter_sunday",
        last_weekday(year, 5, 0): "memorial_day",
        date(year, 7, 4): "independence_day",
        nth_weekday(year, 9, 0, 1): "labor_day",
        thanksgiving: "thanksgiving",
        thanksgiving + timedelta(days=1): "black_friday",
        thanksgiving + timedelta(days=4): "cyber_monday",
        date(year, 12, 24): "christmas_eve",
        date(year, 12, 25): "christmas_day",
        date(year, 12, 31): "new_years_eve",
    }


def event_on(d: date) -> str | None:
    return retail_events(d.year).get(d)
