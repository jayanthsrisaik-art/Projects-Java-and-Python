from datetime import date, timedelta

import pytest

from fiscalcal.calendar import (CalendarConfig, CalendarError, fiscal_day, fiscal_year,
                                fiscal_year_of, load_config, year_end_for_anchor_year)
from fiscalcal.holidays import easter_sunday, nth_weekday
from conftest import ROOT

NRF = CalendarConfig()


def brute_force_year_end(rule: str, year: int, month: int, weekday: int) -> date:
    """Independent oracle: scan candidate days and apply the rule's definition."""
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    anchor = nxt - timedelta(days=1)
    candidates = [anchor + timedelta(days=k) for k in range(-10, 11)]
    candidates = [d for d in candidates if d.weekday() == weekday]
    if rule == "last":
        return max(d for d in candidates if d <= anchor)
    return min(candidates, key=lambda d: abs((d - anchor).days))


@pytest.mark.parametrize("rule", ["last", "nearest"])
def test_year_end_matches_brute_force_for_every_month_and_weekday(rule):
    for month in range(1, 13):
        for wd in range(7):
            cfg = CalendarConfig(year_end_month=month, end_weekday=wd, rule=rule)
            for year in range(1990, 2061):
                assert year_end_for_anchor_year(cfg, year) == brute_force_year_end(rule, year, month, wd)


def test_nrf_known_years():
    fy2023 = fiscal_year(NRF, 2023)
    assert (fy2023.start, fy2023.end, fy2023.weeks) == (date(2023, 1, 29), date(2024, 2, 3), 53)
    assert fiscal_year(NRF, 2024).start == date(2024, 2, 4)
    assert fiscal_year(NRF, 2022).end == date(2023, 1, 28)
    # NRF 4-5-4: fiscal February 2023 is 29 Jan - 25 Feb, March is five weeks.
    assert fy2023.period_bounds(1) == (date(2023, 1, 29), date(2023, 2, 25))
    assert fy2023.period_bounds(2) == (date(2023, 2, 26), date(2023, 4, 1))
    assert fy2023.period_bounds(12) == (date(2023, 12, 31), date(2024, 2, 3))
    assert fy2023.period_weeks() == [4, 5, 4] * 3 + [4, 5, 5]


@pytest.mark.parametrize("rule", ["last", "nearest"])
@pytest.mark.parametrize("month,weekday", [(1, 5), (9, 5), (12, 6), (6, 0)])
def test_years_tile_time_and_400_year_cycle_has_71_long_years(rule, month, weekday):
    cfg = CalendarConfig(year_end_month=month, end_weekday=weekday, rule=rule)
    long_years = 0
    for y in range(2000, 2400):
        fy, nxt = fiscal_year(cfg, y), fiscal_year(cfg, y + 1)
        assert nxt.start == fy.end + timedelta(days=1)
        assert fy.end.weekday() == weekday
        assert (fy.end - fy.start).days + 1 == fy.weeks * 7
        long_years += fy.weeks == 53
        assert not (fy.weeks == 53 and nxt.weeks == 53)
    # 146,097 days per Gregorian cycle = 20,871 weeks = 400 * 52 + 71
    assert long_years == 71


def test_fiscal_day_attributes_across_week_53():
    last = fiscal_day(NRF, date(2024, 2, 3))
    assert (last.fiscal_year, last.fiscal_period, last.fiscal_week, last.is_53rd_week) == (2023, 12, 53, True)
    assert last.comp_date_364 is None and last.comp_date_week is None
    first = fiscal_day(NRF, date(2024, 2, 4))
    assert (first.fiscal_year, first.fiscal_week, first.day_of_week) == (2024, 1, 1)
    # Restated comp is 52 weeks back (FY2023 week 2); unrestated is FY2023 week 1.
    assert first.comp_date_364 == date(2023, 2, 5)
    assert first.comp_date_week == date(2023, 1, 29)


def test_comp_dates_for_every_day():
    d = date(2015, 1, 1)
    while d < date(2030, 1, 1):
        f = fiscal_day(NRF, d)
        if f.is_53rd_week:
            assert f.comp_date_364 is None
        else:
            assert f.comp_date_364 == d - timedelta(days=364)
            assert fiscal_year_of(NRF, f.comp_date_364).year == f.fiscal_year - 1
        if f.comp_date_week:
            c = fiscal_day(NRF, f.comp_date_week)
            assert (c.fiscal_year, c.fiscal_week, c.day_of_week) == (f.fiscal_year - 1, f.fiscal_week, f.day_of_week)
        d += timedelta(days=1)


def test_label_end_and_december_year_end_that_crosses_new_year():
    cfg = load_config(ROOT / "configs" / "dec_nearest_sun_544.toml")
    fy = fiscal_year(cfg, 2020)
    assert (fy.start, fy.end, fy.weeks) == (date(2019, 12, 30), date(2021, 1, 3), 53)
    assert fiscal_year_of(cfg, date(2021, 1, 2)).year == 2020
    assert fy.period_weeks() == [5, 4, 4] * 3 + [5, 4, 5]
    sep = load_config(ROOT / "configs" / "sep_last_sat_445.toml")
    assert fiscal_year(sep, 2024).end == date(2024, 9, 28)
    assert fiscal_year(sep, 2023).weeks == 53


@pytest.mark.parametrize("kwargs", [
    {"pattern": (4, 4, 4)}, {"pattern": (0, 8, 5)}, {"year_end_month": 13},
    {"end_weekday": 7}, {"rule": "closest"}, {"label": "middle"}, {"period_names": ("a",)},
])
def test_invalid_configs_are_rejected(kwargs):
    with pytest.raises(CalendarError):
        CalendarConfig(**kwargs)


def test_load_config_rejects_unknown_weekday(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[calendar]\nend_weekday = "caturday"\n')
    with pytest.raises(CalendarError):
        load_config(p)


def test_holiday_helpers():
    assert easter_sunday(2024) == date(2024, 3, 31)
    assert easter_sunday(2025) == date(2025, 4, 20)
    assert easter_sunday(2038) == date(2038, 4, 25)   # latest possible
    assert easter_sunday(2285) == date(2285, 3, 22)   # earliest possible
    assert nth_weekday(2024, 11, 3, 4) == date(2024, 11, 28)
    for y in range(1900, 2300):
        e = easter_sunday(y)
        assert e.weekday() == 6 and date(y, 3, 22) <= e <= date(y, 4, 25)
