"""Build, validate and export a date dimension with fiscal attributes."""

from __future__ import annotations

import csv
import io
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

from .calendar import WEEKDAYS, CalendarConfig, date_range, fiscal_day, fiscal_year
from .holidays import event_on

COLUMNS = [
    "date", "cal_year", "cal_quarter", "cal_month", "cal_day", "weekday_name",
    "iso_year", "iso_week",
    "fiscal_year", "fiscal_quarter", "fiscal_period", "fiscal_period_name",
    "fiscal_week", "week_of_period", "day_of_fiscal_year", "fiscal_day_of_week",
    "fiscal_year_weeks", "is_53rd_week",
    "fiscal_week_start", "fiscal_period_start", "fiscal_period_end",
    "comp_date_364", "comp_date_week", "retail_event",
]


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def build_rows(cfg: CalendarConfig, start: date, end: date) -> list[dict]:
    if end < start:
        raise ValueError("end date is before start date")
    rows = []
    for d in date_range(start, end):
        f = fiscal_day(cfg, d)
        iso = d.isocalendar()
        rows.append({
            "date": d.isoformat(),
            "cal_year": d.year,
            "cal_quarter": (d.month - 1) // 3 + 1,
            "cal_month": d.month,
            "cal_day": d.day,
            "weekday_name": WEEKDAYS[d.weekday()].capitalize(),
            "iso_year": iso.year,
            "iso_week": iso.week,
            "fiscal_year": f.fiscal_year,
            "fiscal_quarter": f.fiscal_quarter,
            "fiscal_period": f.fiscal_period,
            "fiscal_period_name": cfg.period_name(f.fiscal_period),
            "fiscal_week": f.fiscal_week,
            "week_of_period": f.week_of_period,
            "day_of_fiscal_year": f.day_of_fiscal_year,
            "fiscal_day_of_week": f.day_of_week,
            "fiscal_year_weeks": f.year_weeks,
            "is_53rd_week": int(f.is_53rd_week),
            "fiscal_week_start": f.week_start.isoformat(),
            "fiscal_period_start": f.period_start.isoformat(),
            "fiscal_period_end": f.period_end.isoformat(),
            "comp_date_364": _iso(f.comp_date_364),
            "comp_date_week": _iso(f.comp_date_week),
            "retail_event": event_on(d),
        })
    return rows


def validate_rows(cfg: CalendarConfig, rows: list[dict]) -> list[str]:
    """Structural checks that must hold for any correct 52/53-week dimension.

    Returns a list of human-readable problems (empty = valid). Checks are
    computed from the rows themselves, not by calling the generator again, so
    they catch edits to an exported file too.
    """
    problems: list[str] = []
    if not rows:
        return ["dimension is empty"]
    dates = [date.fromisoformat(r["date"]) for r in rows]
    for prev, cur in zip(dates, dates[1:]):
        if cur - prev != timedelta(days=1):
            problems.append(f"dates not contiguous between {prev} and {cur}")
    first, last = dates[0], dates[-1]

    week_days: Counter = Counter()
    year_weeks: dict[int, set] = defaultdict(set)
    period_weeks: dict[tuple, set] = defaultdict(set)
    for r, d in zip(rows, dates):
        fy, wk, p = int(r["fiscal_year"]), int(r["fiscal_week"]), int(r["fiscal_period"])
        week_days[(fy, wk)] += 1
        year_weeks[fy].add(wk)
        period_weeks[(fy, p)].add(wk)
        if int(r["fiscal_day_of_week"]) == 1 and d.weekday() != (cfg.end_weekday + 1) % 7:
            problems.append(f"{d}: fiscal week starts on {d.strftime('%A')}")
        if int(r["fiscal_quarter"]) != (p - 1) // 3 + 1:
            problems.append(f"{d}: quarter {r['fiscal_quarter']} does not contain period {p}")
        if int(r["is_53rd_week"]) != int(wk == 53):
            problems.append(f"{d}: is_53rd_week flag disagrees with week {wk}")
        for col in ("comp_date_364", "comp_date_week"):
            c = r[col]
            if c:
                c = date.fromisoformat(c)
                if c.weekday() != d.weekday():
                    problems.append(f"{d}: {col} {c} is a different weekday")
        c364 = r["comp_date_364"]
        if c364 and (d - date.fromisoformat(c364)).days != 364:
            problems.append(f"{d}: comp_date_364 is not 364 days back")
        if wk == 53 and c364:
            problems.append(f"{d}: week 53 must not have a 364-day comparable")

    for (fy, wk), n in week_days.items():
        full_range = fiscal_year(cfg, fy)
        wk_start = full_range.start + timedelta(weeks=wk - 1)
        inside = first <= wk_start and wk_start + timedelta(days=6) <= last
        if inside and n != 7:
            problems.append(f"FY{fy} week {wk} has {n} days")

    for fy, weeks in year_weeks.items():
        fyr = fiscal_year(cfg, fy)
        complete = first <= fyr.start and fyr.end <= last
        if not complete:
            continue
        if weeks != set(range(1, len(weeks) + 1)) or len(weeks) not in (52, 53):
            problems.append(f"FY{fy} has weeks {min(weeks)}..{max(weeks)} ({len(weeks)} weeks)")
            continue
        for p in range(1, 13):
            expected = cfg.pattern[(p - 1) % 3] + (1 if p == 12 and len(weeks) == 53 else 0)
            got = len(period_weeks[(fy, p)])
            if got != expected:
                problems.append(f"FY{fy} period {p} has {got} weeks, pattern says {expected}")
    return problems


def write_csv(rows: list[dict], path: str | Path | None = None) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: ("" if r[k] is None else r[k]) for k in COLUMNS})
    text = buf.getvalue()
    if path:
        Path(path).write_text(text, encoding="utf-8")
    return text


def read_csv(path: str | Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        for k, v in r.items():
            if v == "":
                r[k] = None
    return rows


def year_table(cfg: CalendarConfig, first_year: int, last_year: int) -> list[dict]:
    out = []
    for y in range(first_year, last_year + 1):
        fy = fiscal_year(cfg, y)
        out.append({
            "fiscal_year": y,
            "start": fy.start.isoformat(),
            "end": fy.end.isoformat(),
            "weeks": fy.weeks,
            "period_weeks": "-".join(str(w) for w in fy.period_weeks()),
        })
    return out


def check_published(cfg: CalendarConfig, path: str | Path) -> list[str]:
    """Compare generated year boundaries with a published list.

    The file needs columns ``fiscal_year,start,end`` (ISO dates); a ``weeks``
    column is checked when present.
    """
    mismatches = []
    with open(path, newline="", encoding="utf-8") as fh:
        for line_no, r in enumerate(csv.DictReader(fh), start=2):
            fy = fiscal_year(cfg, int(r["fiscal_year"]))
            if fy.start.isoformat() != r["start"] or fy.end.isoformat() != r["end"]:
                mismatches.append(
                    f"line {line_no}: FY{r['fiscal_year']} published {r['start']}..{r['end']}, "
                    f"generated {fy.start}..{fy.end}")
            elif r.get("weeks") and int(r["weeks"]) != fy.weeks:
                mismatches.append(
                    f"line {line_no}: FY{r['fiscal_year']} published {r['weeks']} weeks, generated {fy.weeks}")
    return mismatches
