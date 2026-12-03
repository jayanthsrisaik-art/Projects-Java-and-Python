"""Business-day arithmetic for bank posting windows (weekends + bank holidays)."""
from __future__ import annotations

from datetime import date, timedelta

# US Federal Reserve bank holidays that fall inside the demo period (2026).
DEFAULT_HOLIDAYS = frozenset(
    date.fromisoformat(d)
    for d in ("2026-09-07", "2026-10-12", "2026-11-11", "2026-11-26", "2026-12-25")
)


class Calendar:
    def __init__(self, holidays=DEFAULT_HOLIDAYS):
        self.holidays = frozenset(holidays)

    def is_bday(self, d: date) -> bool:
        return d.weekday() < 5 and d not in self.holidays

    def add(self, d: date, n: int) -> date:
        """Move n business days from d. n=0 rolls a non-business day forward."""
        step = 1 if n >= 0 else -1
        if n == 0:
            while not self.is_bday(d):
                d += timedelta(days=1)
            return d
        remaining = abs(n)
        while remaining:
            d += timedelta(days=step)
            if self.is_bday(d):
                remaining -= 1
        return d

    def diff(self, a: date, b: date) -> int:
        """Signed number of business days from a to b (b counted, a not).

        diff(a, a) == 0; diff(fri, mon) == 1.
        """
        if a == b:
            return 0
        if b < a:
            return -self.diff(b, a)
        n, d = 0, a
        while d < b:
            d += timedelta(days=1)
            if self.is_bday(d):
                n += 1
        return n
