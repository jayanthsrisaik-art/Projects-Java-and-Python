"""Retail (52/53-week) fiscal calendars.

A retail fiscal year always ends on the same weekday, so every year is a whole
number of weeks: usually 52 (364 days), and every five or six years 53 (371 days).
Each quarter is 13 weeks split into three periods ("fiscal months") by a pattern
such as 4-5-4. The 53rd week is appended to the last period of the year.

Two year-end rules are common:

* ``last``    - the last <weekday> of the year-end month
                (e.g. the last Saturday of September).
* ``nearest`` - the <weekday> nearest the last day of the year-end month; it can
                fall up to three days into the next month
                (e.g. the NRF 4-5-4 calendar: the Saturday nearest 31 January).

All functions are pure and work on ``datetime.date``.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path

WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
ONE_DAY = timedelta(days=1)


class CalendarError(ValueError):
    """Raised for invalid configuration or out-of-range lookups."""


@dataclass(frozen=True)
class CalendarConfig:
    """Definition of a 52/53-week calendar.

    ``label`` decides which calendar year names a fiscal year:
    ``start`` -> the year in which the fiscal year (nominally) starts (NRF style:
    FY2023 = 29 Jan 2023 .. 3 Feb 2024); ``end`` -> the year in which it ends
    (FY2024 ends in September 2024).
    """

    name: str = "nrf-454"
    pattern: tuple[int, int, int] = (4, 5, 4)
    year_end_month: int = 1
    end_weekday: int = 5  # Monday=0 .. Sunday=6; 5 = Saturday
    rule: str = "nearest"
    label: str = "start"
    period_names: tuple[str, ...] = field(default=())

    def __post_init__(self) -> None:
        if len(self.pattern) != 3 or any(w < 1 for w in self.pattern) or sum(self.pattern) != 13:
            raise CalendarError(f"pattern must be three positive week counts summing to 13, got {self.pattern}")
        if not 1 <= self.year_end_month <= 12:
            raise CalendarError(f"year_end_month must be 1..12, got {self.year_end_month}")
        if not 0 <= self.end_weekday <= 6:
            raise CalendarError(f"end_weekday must be 0..6, got {self.end_weekday}")
        if self.rule not in ("last", "nearest"):
            raise CalendarError(f"rule must be 'last' or 'nearest', got {self.rule!r}")
        if self.label not in ("start", "end"):
            raise CalendarError(f"label must be 'start' or 'end', got {self.label!r}")
        if self.period_names and len(self.period_names) != 12:
            raise CalendarError("period_names must list exactly 12 names")

    # -- naming -------------------------------------------------------------
    @property
    def _label_offset(self) -> int:
        """fiscal_year = calendar year of the year-end anchor + offset."""
        if self.label == "end" or self.year_end_month == 12:
            return 0
        return -1

    def period_name(self, period: int) -> str:
        if self.period_names:
            return self.period_names[period - 1]
        return f"P{period:02d}"


def load_config(path: str | Path) -> CalendarConfig:
    """Read a calendar definition from TOML (see ``configs/``)."""
    with open(path, "rb") as fh:
        raw = tomllib.load(fh)
    cal = raw.get("calendar", raw)
    weekday = cal.get("end_weekday", "saturday")
    if isinstance(weekday, str):
        if weekday.lower() not in WEEKDAYS:
            raise CalendarError(f"unknown weekday {weekday!r}")
        weekday = WEEKDAYS.index(weekday.lower())
    pattern = cal.get("pattern", "4-5-4")
    if isinstance(pattern, str):
        try:
            pattern = tuple(int(p) for p in pattern.split("-"))
        except ValueError as exc:
            raise CalendarError(f"bad pattern {pattern!r}") from exc
    return CalendarConfig(
        name=cal.get("name", Path(path).stem),
        pattern=tuple(pattern),
        year_end_month=int(cal.get("year_end_month", 1)),
        end_weekday=int(weekday),
        rule=cal.get("rule", "nearest"),
        label=cal.get("label", "start"),
        period_names=tuple(cal.get("period_names", ())),
    )


# -- year boundaries ---------------------------------------------------------

def _last_day_of_month(year: int, month: int) -> date:
    if month == 12:
        return date(year, 12, 31)
    return date(year, month + 1, 1) - ONE_DAY


def year_end_for_anchor_year(cfg: CalendarConfig, anchor_year: int) -> date:
    """Last day of the fiscal year whose year-end month falls in ``anchor_year``."""
    anchor = _last_day_of_month(anchor_year, cfg.year_end_month)
    back = (anchor.weekday() - cfg.end_weekday) % 7  # days back to the end weekday
    if cfg.rule == "last" or back <= 3:
        return anchor - timedelta(days=back)
    return anchor + timedelta(days=7 - back)


@dataclass(frozen=True)
class FiscalYear:
    year: int
    start: date
    end: date
    weeks: int
    # start week (1-based) of each of the 12 periods, plus 53/54 sentinel
    period_start_weeks: tuple[int, ...]

    def period_bounds(self, period: int) -> tuple[date, date]:
        first_week = self.period_start_weeks[period - 1]
        last_week = self.period_start_weeks[period] - 1
        return (self.start + timedelta(weeks=first_week - 1),
                self.start + timedelta(weeks=last_week, days=-1))

    def period_weeks(self) -> list[int]:
        s = self.period_start_weeks
        return [s[i + 1] - s[i] for i in range(12)]


@lru_cache(maxsize=4096)
def fiscal_year(cfg: CalendarConfig, year: int) -> FiscalYear:
    anchor_year = year - cfg._label_offset
    end = year_end_for_anchor_year(cfg, anchor_year)
    start = year_end_for_anchor_year(cfg, anchor_year - 1) + ONE_DAY
    days = (end - start).days + 1
    if days % 7 or days // 7 not in (52, 53):  # pragma: no cover - guarded by construction
        raise CalendarError(f"fiscal year {year} has {days} days")
    weeks = days // 7
    starts = [1]
    for _quarter in range(4):
        for w in cfg.pattern:
            starts.append(starts[-1] + w)
    # starts has 13 entries; the last one is 53 (one past week 52).
    if weeks == 53:
        starts[-1] = 54  # week 53 belongs to period 12
    return FiscalYear(year, start, end, weeks, tuple(starts))


def fiscal_year_of(cfg: CalendarConfig, d: date) -> FiscalYear:
    guess = d.year + cfg._label_offset
    for y in (guess, guess + 1, guess - 1):
        fy = fiscal_year(cfg, y)
        if fy.start <= d <= fy.end:
            return fy
    raise CalendarError(f"no fiscal year found for {d}")  # pragma: no cover


@dataclass(frozen=True)
class FiscalDay:
    date: date
    fiscal_year: int
    fiscal_quarter: int
    fiscal_period: int
    fiscal_week: int
    week_of_period: int
    day_of_fiscal_year: int
    day_of_week: int  # 1 = first day of the fiscal week
    is_53rd_week: bool
    year_weeks: int
    week_start: date
    period_start: date
    period_end: date
    comp_date_364: date | None
    comp_date_week: date | None


def fiscal_day(cfg: CalendarConfig, d: date) -> FiscalDay:
    fy = fiscal_year_of(cfg, d)
    idx = (d - fy.start).days
    week = idx // 7 + 1
    period = next(p for p in range(1, 13) if fy.period_start_weeks[p] > week)
    p_start, p_end = fy.period_bounds(period)

    # Restated comp: the same weekday 52 weeks earlier, unless that is still the
    # same fiscal year (only happens inside week 53, which has no comparable).
    back = d - timedelta(days=364)
    comp_364 = back if fiscal_year_of(cfg, back).year == fy.year - 1 else None

    # Unrestated comp: same fiscal week number and weekday one fiscal year back.
    prior = fiscal_year(cfg, fy.year - 1)
    comp_week = prior.start + timedelta(days=idx) if week <= prior.weeks else None

    return FiscalDay(
        date=d,
        fiscal_year=fy.year,
        fiscal_quarter=(period - 1) // 3 + 1,
        fiscal_period=period,
        fiscal_week=week,
        week_of_period=week - fy.period_start_weeks[period - 1] + 1,
        day_of_fiscal_year=idx + 1,
        day_of_week=idx % 7 + 1,
        is_53rd_week=week == 53,
        year_weeks=fy.weeks,
        week_start=fy.start + timedelta(weeks=week - 1),
        period_start=p_start,
        period_end=p_end,
        comp_date_364=comp_364,
        comp_date_week=comp_week,
    )


def date_range(start: date, end: date):
    d = start
    while d <= end:
        yield d
        d += ONE_DAY
