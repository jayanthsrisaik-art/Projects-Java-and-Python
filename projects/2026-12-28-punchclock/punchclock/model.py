"""Data types and the pay policy shared by every stage."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

HOUR = 3600
MINUTE = 60


@dataclass(frozen=True)
class Policy:
    """Rules that turn punches into paid time. All durations are in seconds."""

    debounce_seconds: int = 3 * MINUTE  # repeated same-kind punches closer than this are one punch
    max_segment_seconds: int = 14 * HOUR  # an IN with no OUT within this is an unpaired punch
    break_join_seconds: int = 2 * HOUR  # gaps up to this between segments are breaks inside one shift
    meal_after_seconds: int = 6 * HOUR  # a shift with more work than this needs a meal break...
    meal_min_seconds: int = 30 * MINUTE  # ...of at least this long
    long_shift_seconds: int = 13 * HOUR  # warn above this much work in one shift
    daily_ot_seconds: int = 8 * HOUR  # work beyond this per day is overtime (1.5x)
    daily_dt_seconds: int = 12 * HOUR  # work beyond this per day is double time (2x)
    weekly_ot_seconds: int = 40 * HOUR  # regular time beyond this per week is overtime
    attribution: str = "shift_start"  # or "split_midnight"
    week_start: int = 0  # 0 = Monday ... 6 = Sunday

    def __post_init__(self) -> None:
        if self.attribution not in ("shift_start", "split_midnight"):
            raise ValueError(f"unknown attribution {self.attribution!r}")
        if not 0 <= self.week_start <= 6:
            raise ValueError("week_start must be 0..6")
        if self.daily_dt_seconds < self.daily_ot_seconds:
            raise ValueError("daily_dt_seconds must be >= daily_ot_seconds")


@dataclass
class Punch:
    """One validated input row."""

    punch_key: str
    employee_id: str
    site_tz: str
    local_time: datetime  # naive wall-clock time at the site
    utc_offset_seconds: int | None  # offset reported by the device, if any
    kind: str | None  # "IN", "OUT" or None when the terminal did not say
    source: str
    line: int


@dataclass
class ResolvedPunch:
    punch: Punch
    utc: datetime  # aware, UTC
    tz_status: str  # ok | offset | ambiguous_resolved | ambiguous_guess | nonexistent | offset_mismatch
    kind: str | None = None  # final kind after inference
    inferred: bool = False

    @property
    def employee_id(self) -> str:
        return self.punch.employee_id


@dataclass
class Segment:
    """A worked interval between an IN and its OUT."""

    employee_id: str
    start: ResolvedPunch
    end: ResolvedPunch

    @property
    def seconds(self) -> int:
        return int((self.end.utc - self.start.utc).total_seconds())


@dataclass
class Shift:
    employee_id: str
    shift_id: str
    site_tz: str
    segments: list[Segment]
    work_date: date
    warnings: list[str] = field(default_factory=list)

    @property
    def start(self) -> datetime:
        return self.segments[0].start.utc

    @property
    def end(self) -> datetime:
        return self.segments[-1].end.utc

    @property
    def worked_seconds(self) -> int:
        return sum(s.seconds for s in self.segments)

    @property
    def break_seconds(self) -> int:
        return int((self.end - self.start).total_seconds()) - self.worked_seconds


@dataclass
class Exception_:
    """A punch problem that blocks automatic payment of a week."""

    employee_id: str
    kind: str  # missing_out | missing_in
    punch: ResolvedPunch
    detail: str


@dataclass(frozen=True)
class DayPay:
    employee_id: str
    work_date: date
    week_start: date
    worked: int
    regular: int
    overtime: int
    doubletime: int
