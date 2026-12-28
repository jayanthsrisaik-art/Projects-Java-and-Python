"""Shifts -> worked seconds per work date -> regular / overtime / double time per day and week."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from .core import BLOCKING_TZ, CoreResult
from .model import DayPay, Policy, Shift
from .tz import local_midnight_utc, to_local


def week_start(d: date, policy: Policy) -> date:
    return d - timedelta(days=(d.weekday() - policy.week_start) % 7)


def day_seconds(shifts: list[Shift], policy: Policy) -> dict[tuple[str, date], int]:
    """Worked seconds per (employee, work date).

    ``shift_start``: the whole shift belongs to the local date it started on.
    ``split_midnight``: each segment is cut at local midnight (DST-aware: a 23 h or 25 h day
    is measured in real elapsed time).
    """
    out: dict[tuple[str, date], int] = defaultdict(int)
    for sh in shifts:
        if policy.attribution == "shift_start":
            out[(sh.employee_id, sh.work_date)] += sh.worked_seconds
            continue
        for seg in sh.segments:
            cur = seg.start.utc
            end = seg.end.utc
            while cur < end:
                d = to_local(cur, sh.site_tz).date()
                nxt = local_midnight_utc(d + timedelta(days=1), sh.site_tz)
                stop = min(nxt, end)
                out[(sh.employee_id, d)] += int((stop - cur).total_seconds())
                cur = stop
    return dict(out)


def compute_pay(days: dict[tuple[str, date], int], policy: Policy) -> list[DayPay]:
    """Daily then weekly overtime without pyramiding.

    Per day: up to ``daily_ot`` is regular, up to ``daily_dt`` overtime, the rest double time.
    Per week, in date order: regular time past ``weekly_ot`` becomes overtime.
    """
    by_emp: dict[str, list[tuple[date, int]]] = defaultdict(list)
    for (emp, d), secs in days.items():
        by_emp[emp].append((d, secs))
    out: list[DayPay] = []
    for emp in sorted(by_emp):
        week_regular: dict[date, int] = defaultdict(int)
        for d, secs in sorted(by_emp[emp]):
            ws = week_start(d, policy)
            reg = min(secs, policy.daily_ot_seconds)
            ot = min(max(secs - policy.daily_ot_seconds, 0), policy.daily_dt_seconds - policy.daily_ot_seconds)
            dt = max(secs - policy.daily_dt_seconds, 0)
            room = max(policy.weekly_ot_seconds - week_regular[ws], 0)
            moved = max(reg - room, 0)
            reg -= moved
            ot += moved
            week_regular[ws] += reg
            out.append(DayPay(emp, d, ws, secs, reg, ot, dt))
    return out


def weekly(day_pay: list[DayPay], core: CoreResult, policy: Policy) -> list[dict]:
    """One row per employee-week with a ``needs_review`` gate.

    A week needs review when it holds an unpaired punch, or a shift whose instants had to be
    guessed. Compliance warnings (no meal break, long shift) are reported but do not block.
    """
    rows: dict[tuple[str, date], dict] = {}

    def row(emp: str, ws: date) -> dict:
        key = (emp, ws)
        if key not in rows:
            rows[key] = {"employee_id": emp, "week_start": ws, "days": 0, "worked": 0, "regular": 0,
                         "overtime": 0, "doubletime": 0, "exceptions": 0, "blocking_warnings": 0,
                         "compliance_warnings": 0}
        return rows[key]

    for dp in day_pay:
        r = row(dp.employee_id, dp.week_start)
        r["days"] += 1 if dp.worked else 0
        r["worked"] += dp.worked
        r["regular"] += dp.regular
        r["overtime"] += dp.overtime
        r["doubletime"] += dp.doubletime
    for ex in core.exceptions:
        d = to_local(ex.punch.utc, ex.punch.punch.site_tz).date()
        row(ex.employee_id, week_start(d, policy))["exceptions"] += 1
    for sh in core.shifts:
        r = row(sh.employee_id, week_start(sh.work_date, policy))
        r["blocking_warnings"] += sum(1 for w in sh.warnings if w in BLOCKING_TZ)
        r["compliance_warnings"] += sum(1 for w in sh.warnings if w in ("no_meal_break", "long_shift"))
    out = []
    for key in sorted(rows):
        r = rows[key]
        r["needs_review"] = bool(r["exceptions"] or r["blocking_warnings"])
        out.append(r)
    return out
