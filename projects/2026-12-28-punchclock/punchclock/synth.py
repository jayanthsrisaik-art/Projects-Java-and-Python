"""Synthetic timeclock data with ground truth.

True shifts are generated as real elapsed time in UTC (a person who starts at 22:00 and
works 8 h works 8 h even if the clocks fall back). Punches are then written the way
terminals write them: local wall-clock time, an offset only from devices that know it,
blank kinds from terminals without IN/OUT buttons, double badges and forgotten punches.
"""
from __future__ import annotations

import csv
import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from .tz import UTC, candidates, to_local

ZONES = ["America/New_York", "America/Chicago", "America/Los_Angeles", "Europe/London", "Europe/Berlin"]
SEASONS = {"fall": (date(2026, 10, 19), 4), "spring": (date(2026, 3, 2), 5)}
PATTERNS = {"day": (7 * 60, 9 * 60 + 30), "evening": (14 * 60, 16 * 60), "night": (21 * 60, 23 * 60)}


@dataclass
class TrueShift:
    employee_id: str
    site_tz: str
    work_date: date
    segments: list[tuple[datetime, datetime]]
    broken: bool = False

    @property
    def worked_seconds(self) -> int:
        return int(sum((b - a).total_seconds() for a, b in self.segments))


@dataclass
class SynthData:
    rows: list[dict]
    truth: list[TrueShift]
    meta: dict = field(default_factory=dict)


def generate(seed: int, season: str = "fall", n_employees: int = 60, p_drop: float = 0.015,
             p_double: float = 0.04) -> SynthData:
    rng = random.Random(seed)
    start_day, n_weeks = SEASONS[season]
    rows: list[dict] = []
    truth: list[TrueShift] = []
    for e in range(n_employees):
        emp = f"S{seed}{season[0].upper()}{e:03d}"
        tz_name = rng.choice(ZONES)
        pattern = rng.choices(list(PATTERNS), weights=[5, 3, 2])[0]
        blank_terminal = rng.random() < 0.3
        badge_has_offset = rng.random() < 0.5
        prev_end: datetime | None = None
        for w in range(n_weeks):
            week_days = [start_day + timedelta(days=7 * w + i) for i in range(7)]
            n_days = 6 if rng.random() < 0.25 else 5
            if pattern == "day":
                pool = week_days[:5] + ([rng.choice(week_days[5:])] if n_days == 6 else [])
                days = pool
            else:
                days = sorted(rng.sample(week_days, n_days))
            for d in days:
                lo, hi = PATTERNS[pattern]
                start_min = rng.randrange(lo, hi + 1, 15) + rng.randint(-7, 7)
                naive = datetime(d.year, d.month, d.day) + timedelta(minutes=start_min)
                cands = candidates(naive, tz_name)
                while not cands:  # start fell in a spring-forward gap: start an hour later
                    naive += timedelta(hours=1)
                    cands = candidates(naive, tz_name)
                start = rng.choice(cands)
                if prev_end is not None and start < prev_end + timedelta(hours=8):
                    continue
                work = 750 if rng.random() < 0.08 else rng.randint(450, 630)
                if work > 360 and rng.random() < 0.9:
                    first = int(work * rng.uniform(0.45, 0.6))
                    brk = rng.randint(30, 45)
                    mid_out = start + timedelta(minutes=first)
                    mid_in = mid_out + timedelta(minutes=brk)
                    end = mid_in + timedelta(minutes=work - first)
                    segs = [(start, mid_out), (mid_in, end)]
                else:
                    end = start + timedelta(minutes=work)
                    segs = [(start, end)]
                prev_end = end
                local_date = to_local(start, tz_name).date()
                ts = TrueShift(emp, tz_name, local_date, segs)
                for a, b in segs:
                    for instant, kind in ((a, "IN"), (b, "OUT")):
                        if rng.random() < p_drop:
                            ts.broken = True
                            continue
                        row = _punch_row(rng, emp, tz_name, instant, kind, blank_terminal, badge_has_offset)
                        rows.append(row)
                        if rng.random() < p_double:
                            dup = dict(row)
                            later = instant + timedelta(minutes=rng.randint(0, 2))
                            dup["local_time"] = to_local(later, tz_name).strftime("%Y-%m-%d %H:%M")
                            if dup["utc_offset"]:
                                dup["utc_offset"] = _fmt_offset(later, tz_name)
                            rows.append(dup)
                truth.append(ts)
    rng.shuffle(rows)
    return SynthData(rows, truth, {"seed": seed, "season": season, "employees": n_employees})


def _fmt_offset(instant: datetime, tz_name: str) -> str:
    off = int(to_local(instant, tz_name).utcoffset().total_seconds())
    sign = "-" if off < 0 else "+"
    off = abs(off)
    return f"{sign}{off // 3600:02d}:{off % 3600 // 60:02d}"


def _punch_row(rng, emp, tz_name, instant, kind, blank_terminal, badge_has_offset) -> dict:
    source = rng.choices(["badge", "mobile", "manual"], weights=[65, 25, 10])[0]
    has_offset = source == "mobile" or (source == "badge" and badge_has_offset)
    blank = source == "badge" and blank_terminal
    return {
        "employee_id": emp, "site_tz": tz_name,
        "local_time": to_local(instant, tz_name).strftime("%Y-%m-%d %H:%M"),
        "utc_offset": _fmt_offset(instant, tz_name) if has_offset else "",
        "kind": "" if blank else kind, "source": source,
    }


def write_csv(data: SynthData, path: str | Path) -> None:
    with Path(path).open("w", newline="") as fh:
        w = csv.DictWriter(fh, ["employee_id", "site_tz", "local_time", "utc_offset", "kind", "source"],
                           lineterminator="\n")
        w.writeheader()
        w.writerows(data.rows)


def to_csv_text(data: SynthData) -> str:
    import io
    buf = io.StringIO()
    w = csv.DictWriter(buf, ["employee_id", "site_tz", "local_time", "utc_offset", "kind", "source"],
                       lineterminator="\n")
    w.writeheader()
    w.writerows(data.rows)
    return buf.getvalue()


def dst_dates(tz_name: str, start: date, days: int) -> set[date]:
    """Local dates in the window on which the UTC offset changes."""
    out = set()
    for i in range(days):
        d = start + timedelta(days=i)
        a = datetime(d.year, d.month, d.day, 12, tzinfo=UTC)
        if to_local(a - timedelta(hours=12), tz_name).utcoffset() != to_local(a + timedelta(hours=12),
                                                                                  tz_name).utcoffset():
            out.add(d)
    return out
