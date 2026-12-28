import random
from datetime import date, timedelta

import pytest

from punchclock.core import process
from punchclock.model import HOUR, Policy
from punchclock.oracle import pay_by_minute
from punchclock.timesheet import compute_pay, day_seconds, week_start

from helpers import P


def test_daily_then_weekly_overtime_without_pyramiding():
    pol = Policy()
    mon = date(2026, 6, 1)
    days = {("A", mon + timedelta(days=i)): 9 * HOUR for i in range(5)}  # 5 x 9 h
    days[("A", mon + timedelta(days=5))] = 13 * HOUR  # Saturday 13 h
    pay = {d.work_date.weekday(): d for d in compute_pay(days, pol)}
    assert [(pay[i].regular, pay[i].overtime) for i in range(5)] == [(8 * HOUR, 1 * HOUR)] * 5
    sat = pay[5]  # 40 h regular reached by Friday: Saturday's first 8 h become weekly OT
    assert (sat.regular, sat.overtime, sat.doubletime) == (0, 12 * HOUR, 1 * HOUR)


def test_matches_minute_oracle_on_random_weeks():
    rng = random.Random(7)
    for trial in range(300):
        pol = Policy(week_start=rng.randint(0, 6), daily_ot_seconds=rng.choice([8, 10]) * HOUR,
                     daily_dt_seconds=12 * HOUR, weekly_ot_seconds=rng.choice([32, 40]) * HOUR)
        days = {}
        for emp in ("A", "B"):
            for i in range(rng.randint(1, 16)):
                days[(emp, date(2026, 1, 1) + timedelta(days=rng.randint(0, 20)))] = rng.randint(0, 16 * 60) * 60
        got = {(d.employee_id, d.work_date): (d.regular, d.overtime, d.doubletime) for d in compute_pay(days, pol)}
        assert got == pay_by_minute(days, pol), trial


def test_split_midnight_on_dst_night_uses_real_hours():
    pol = Policy(attribution="split_midnight")
    res = process([P("A", "2026-03-07 20:00", "IN"), P("A", "2026-03-08 06:00", "OUT")], pol)
    days = day_seconds(res.shifts, pol)
    assert days == {("A", date(2026, 3, 7)): 4 * HOUR, ("A", date(2026, 3, 8)): 5 * HOUR}
    start = day_seconds(res.shifts, Policy())
    assert start == {("A", date(2026, 3, 7)): 9 * HOUR}


def test_week_start_setting():
    assert week_start(date(2026, 6, 3), Policy()) == date(2026, 6, 1)  # Monday
    assert week_start(date(2026, 6, 3), Policy(week_start=6)) == date(2026, 5, 31)  # Sunday


def test_policy_validation():
    with pytest.raises(ValueError):
        Policy(attribution="nearest")
    with pytest.raises(ValueError):
        Policy(daily_ot_seconds=10 * HOUR, daily_dt_seconds=8 * HOUR)
