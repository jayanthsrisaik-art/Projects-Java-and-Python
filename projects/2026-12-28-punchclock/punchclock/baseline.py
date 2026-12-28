"""The spreadsheet approach payroll teams start with, used as a baseline.

Sort each employee's punches by local time, pair them two by two, subtract wall-clock
times, and credit the pair to the local date it started on. No time zones, no debounce,
punch kinds ignored. A week is flagged only if it holds an odd number of punches.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from .model import Policy, Punch
from .timesheet import week_start


def naive_days(punches: list[Punch], policy: Policy) -> tuple[dict[tuple[str, date], int], set[tuple[str, date]]]:
    by_emp: dict[str, list[Punch]] = defaultdict(list)
    for p in punches:
        by_emp[p.employee_id].append(p)
    days: dict[tuple[str, date], int] = defaultdict(int)
    flagged: set[tuple[str, date]] = set()
    for emp, ps in by_emp.items():
        ps.sort(key=lambda p: (p.local_time, p.line))
        counts: dict[date, int] = defaultdict(int)
        for p in ps:
            counts[week_start(p.local_time.date(), policy)] += 1
        flagged |= {(emp, ws) for ws, n in counts.items() if n % 2}
        for a, b in zip(ps[0::2], ps[1::2]):
            days[(emp, a.local_time.date())] += int((b.local_time - a.local_time).total_seconds())
    return dict(days), flagged
