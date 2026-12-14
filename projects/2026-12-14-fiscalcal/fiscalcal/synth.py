"""Synthetic multi-store daily sales with a known like-for-like growth path.

sales(store, day) = scale(store) * trend(day) * weekday(day) * season(day)
                    * event(day) * noise

``trend`` is shared by every store, so the true like-for-like growth between
two sets of days is mean(trend over current days) / mean(trend over prior days)
- 1. Everything else is the calendar noise that a comp-sales method has to
cancel: weekday mix, Easter and Thanksgiving moving between months, leap days,
the 53rd week, and stores opening and closing.
"""

from __future__ import annotations

import csv
import math
import random
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from .calendar import date_range
from .holidays import easter_sunday, nth_weekday

WEEKDAY_FACTOR = [0.82, 0.78, 0.84, 0.93, 1.18, 1.48, 1.05]  # Mon..Sun


@dataclass
class Store:
    store_id: str
    open_date: date
    close_date: date | None  # first day closed (exclusive)
    scale: float


@dataclass
class SalesData:
    stores: list[Store]
    sales: list[tuple[str, date, float]]
    trend: dict[date, float]


def event_factor(d: date) -> float:
    y = d.year
    tg = nth_weekday(y, 11, 3, 4)
    easter = easter_sunday(y)
    special = {
        tg - timedelta(days=1): 1.25,
        tg: 0.35,
        tg + timedelta(days=1): 2.7,   # Black Friday
        tg + timedelta(days=2): 1.7,
        tg + timedelta(days=3): 1.3,
        easter - timedelta(days=3): 1.25,
        easter - timedelta(days=2): 1.4,
        easter - timedelta(days=1): 1.6,
        easter: 0.45,
        date(y, 7, 4): 0.7,
        date(y, 12, 24): 1.3,
        date(y, 12, 25): 0.05,
        date(y, 12, 26): 1.5,
        date(y, 1, 1): 0.4,
    }
    f = special.get(d, 1.0)
    if d.month == 12 and d.day <= 23:  # Christmas build-up
        f *= 1.0 + 0.9 * math.exp(-((d.day - 21) / 7.0) ** 2)
    return f


def season_factor(d: date) -> float:
    doy = d.timetuple().tm_yday
    return 1.0 + 0.10 * math.cos(2 * math.pi * (doy - 190) / 365.25)


def generate(start: date, end: date, n_stores: int = 20, seed: int = 0,
             noise: float = 0.05, churn: bool = True) -> SalesData:
    """Generate sales for ``start..end`` (inclusive).

    Annual like-for-like growth is drawn per calendar year from U(-2%, +8%).
    With ``churn`` about a third of the stores open after ``start`` and a few
    close before ``end``.
    """
    rng = random.Random(seed)
    years = range(start.year, end.year + 1)
    annual = {y: rng.uniform(-0.02, 0.08) for y in years}

    trend: dict[date, float] = {}
    level = 0.0
    for d in date_range(start, end):
        level += math.log1p(annual[d.year]) / 365.25
        trend[d] = math.exp(level)

    span = (end - start).days
    stores = []
    for i in range(n_stores):
        open_d, close_d = start, None
        if churn and i % 3 == 2:
            open_d = start + timedelta(days=rng.randrange(30, max(31, span - 60)))
        if churn and i % 7 == 5:
            lo = max(span // 3, (open_d - start).days + 400)
            if lo < span - 30:
                close_d = start + timedelta(days=rng.randrange(lo, span - 30))
        stores.append(Store(f"S{i + 1:03d}", open_d, close_d, rng.uniform(4000, 16000)))

    sales = []
    for d in date_range(start, end):
        base = trend[d] * WEEKDAY_FACTOR[d.weekday()] * season_factor(d) * event_factor(d)
        for s in stores:
            if d < s.open_date or (s.close_date and d >= s.close_date):
                continue
            eps = math.exp(rng.gauss(0.0, noise) - noise * noise / 2) if noise else 1.0
            sales.append((s.store_id, d, round(s.scale * base * eps, 2)))
    return SalesData(stores, sales, trend)


def true_growth(trend: dict[date, float], cur: tuple[date, date], prev: tuple[date, date]) -> float:
    def mean(a: date, b: date) -> float:
        vals = [trend[d] for d in date_range(a, b)]
        return sum(vals) / len(vals)
    return mean(*cur) / mean(*prev) - 1.0


def write(data: SalesData, out_dir: str | Path) -> None:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "stores.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["store_id", "open_date", "close_date"])
        for s in data.stores:
            w.writerow([s.store_id, s.open_date.isoformat(),
                        s.close_date.isoformat() if s.close_date else ""])
    with open(out / "sales.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["store_id", "date", "sales"])
        for sid, d, v in data.sales:
            w.writerow([sid, d.isoformat(), f"{v:.2f}"])
    with open(out / "trend.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(["date", "trend"])
        for d, v in data.trend.items():
            w.writerow([d.isoformat(), f"{v:.10f}"])
