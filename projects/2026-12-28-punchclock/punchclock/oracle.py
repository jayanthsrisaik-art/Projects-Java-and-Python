"""Minute-by-minute reference for the pay rules, written independently of compute_pay."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

from .model import Policy


def pay_by_minute(days: dict[tuple[str, date], int], policy: Policy) -> dict[tuple[str, date], tuple[int, int, int]]:
    """Walk every worked minute in date order and classify it. Inputs must be whole minutes."""
    ot_at = policy.daily_ot_seconds // 60
    dt_at = policy.daily_dt_seconds // 60
    week_cap = policy.weekly_ot_seconds // 60
    out = {}
    regular_in_week: dict[tuple[str, date], int] = defaultdict(int)
    for (emp, d) in sorted(days, key=lambda k: (k[0], k[1])):
        secs = days[(emp, d)]
        if secs % 60:
            raise ValueError("oracle needs whole minutes")
        wk = (emp, d - timedelta(days=(d.weekday() - policy.week_start) % 7))
        reg = ot = dt = 0
        for minute in range(secs // 60):
            if minute >= dt_at:
                dt += 1
            elif minute >= ot_at:
                ot += 1
            elif regular_in_week[wk] >= week_cap:
                ot += 1
            else:
                reg += 1
                regular_in_week[wk] += 1
        out[(emp, d)] = (reg * 60, ot * 60, dt * 60)
    return out
