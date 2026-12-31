"""Hand-computed scenarios; every test runs against both engines."""

import pytest

from conftest import PLANS, ev
from mrrbridge.loaders import ConfigError
from mrrbridge.report import check_invariants


def by_month(res):
    return {r["month"]: r for r in res.bridge}


def cats(res, month):
    return {m[1]: (m[2], m[4]) for m in res.movements if m[0] == month}


def test_new_expansion_contraction_churn(engine):
    events = [
        ev("1", "a", "sa", "start", "2026-01-05", "basic_m", 2),          # 100
        ev("2", "b", "sb", "start", "2026-01-07", "basic_m", 4),          # 200
        ev("3", "a", "sa", "change", "2026-02-02", "basic_m", 3),         # 150
        ev("4", "b", "sb", "change", "2026-02-09", "basic_m", 4, 50),     # 100
        ev("5", "b", "sb", "cancel", "2026-03-31"),
    ]
    res = engine(events, PLANS, {}, "2026-01", "2026-03")
    b = by_month(res)
    assert b["2026-01"]["new"] == 30000 and b["2026-01"]["closing"] == 30000
    assert cats(res, "2026-02") == {"a": ("expansion", 5000), "b": ("contraction", -10000)}
    assert b["2026-03"]["churn"] == -10000           # cancel on the last day counts
    assert b["2026-03"]["closing"] == 15000
    assert check_invariants(res) == []


def test_reactivation_needs_history_before_the_range(engine):
    events = [
        ev("1", "a", "sa", "start", "2025-06-01", "basic_m", 1),
        ev("2", "a", "sa", "cancel", "2025-08-15"),
        ev("3", "a", "sa2", "start", "2026-02-01", "basic_m", 2),
        ev("4", "n", "sn", "start", "2026-02-01", "basic_m", 1),
    ]
    res = engine(events, PLANS, {}, "2026-01", "2026-03")
    assert cats(res, "2026-02") == {"a": ("reactivation", 10000), "n": ("new", 5000)}


def test_annual_plans_are_normalised_with_half_up_rounding(engine):
    events = [
        ev("1", "a", "sa", "start", "2026-01-01", "team_y", 7),  # 7*1200/12 = 700.00
        ev("2", "b", "sb", "start", "2026-01-01", "odd_y", 1),   # 1.50/12 = 0.125 -> 0.13
        ev("3", "c", "sc", "start", "2026-01-01", "team_y", 1, 33),  # 100*0.67 = 67.00
    ]
    res = engine(events, PLANS, {}, "2026-01", "2026-01")
    assert {m[1]: m[6] for m in res.movements} == {"a": 70000, "b": 13, "c": 6700}


def test_start_and_cancel_inside_one_month_is_invisible(engine):
    events = [
        ev("1", "a", "sa", "start", "2026-02-03", "basic_m", 1),
        ev("2", "a", "sa", "cancel", "2026-02-20"),
    ]
    res = engine(events, PLANS, {}, "2026-01", "2026-03")
    assert res.movements == [] and res.accepted_events == 2


def test_fx_effect_is_separated_from_business_movement(engine):
    rates = {("2025-12", "EUR"): 1_100_000, ("2026-01", "EUR"): 1_200_000}
    events = [
        ev("1", "a", "sa", "start", "2025-11-01", "euro_m", 3),           # 120 EUR
        ev("2", "a", "sa", "change", "2026-01-10", "euro_m", 2),          # 80 EUR
    ]
    res = engine(events, PLANS, rates, "2026-01", "2026-01")
    (m,) = res.movements
    # opening 120*1.1 = 132; base 80*1.1 = 88; closing 80*1.2 = 96
    assert m == ("2026-01", "a", "contraction", 13200, -4400, 800, 9600)


def test_same_day_correction_latest_ingestion_wins_regardless_of_file_order(engine):
    first = ev("1", "a", "sa", "start", "2026-01-10", "basic_m", 5, ing="2026-01-10T09:00:00")
    fix = ev("2", "a", "sa", "change", "2026-01-10", "basic_m", 4, ing="2026-01-12T09:00:00")
    for order in ([first, fix], [fix, first]):
        res = engine(order, PLANS, {}, "2026-01", "2026-01")
        assert res.bridge[0]["closing"] == 20000


def test_duplicate_event_id_keeps_latest_ingestion(engine):
    old = ev("1", "a", "sa", "start", "2026-01-10", "basic_m", 5, ing="2026-01-10T09:00:00")
    new = ev("1", "a", "sa", "start", "2026-01-10", "basic_m", 2, ing="2026-01-11T09:00:00")
    res = engine([new, old], PLANS, {}, "2026-01", "2026-01")
    assert res.bridge[0]["closing"] == 10000
    assert res.rejects == [(3, "1", "superseded_duplicate")]


def test_validation_reasons(engine):
    good = dict(customer="a", sub="s", kind="start", eff="2026-01-02", plan="basic_m", qty=1)
    rows = [
        ev("", "a", "s1", "start", "2026-01-02", "basic_m", 1),
        ev("2", "a", "s2", "renew", "2026-01-02", "basic_m", 1),
        ev("3", "a", "s3", "start", "2026-02-30", "basic_m", 1),
        ev("4", "a", "s4", "start", "2026-01-02", "basic_m", 1, ing="2026-01-02 09:00"),
        ev("5", "", "s5", "start", "2026-01-02", "basic_m", 1),
        ev("6", "a", "s6", "start", "2026-01-02", "gold", 1),
        ev("7", "a", "s7", "start", "2026-01-02", "basic_m", "1.5"),
        ev("8", "a", "s8", "start", "2026-01-02", "basic_m", 1, 101),
        ev("9", "a", "s9", "cancel", "2026-01-20"),  # cancel needs no plan/qty: valid
    ]
    res = engine(rows, PLANS, {}, "2026-01", "2026-01")
    assert [r[2] for r in res.rejects] == [
        "missing_event_id", "bad_event_type", "bad_effective_date", "bad_ingested_at",
        "missing_ids", "unknown_plan", "bad_quantity", "bad_discount",
    ]
    assert res.accepted_events == 1 and good


def test_subscription_owned_by_two_customers_is_quarantined(engine):
    rows = [
        ev("1", "a", "s", "start", "2026-01-02", "basic_m", 1),
        ev("2", "b", "s", "change", "2026-01-09", "basic_m", 3),
        ev("3", "c", "t", "start", "2026-01-02", "basic_m", 1),
    ]
    res = engine(rows, PLANS, {}, "2026-01", "2026-01")
    assert {r[2] for r in res.rejects} == {"subscription_customer_conflict"}
    assert [m[1] for m in res.movements] == ["c"]


def test_as_of_hides_late_rows_without_rejecting_them(engine):
    rows = [
        ev("1", "a", "s", "start", "2026-01-02", "basic_m", 1),
        ev("2", "b", "t", "start", "2026-01-05", "basic_m", 1, ing="2026-02-20T00:00:00"),
        ev("3", "b", "u", "start", "2026-01-05", "basic_m", 0, ing="2026-02-20T00:00:00"),
    ]
    res = engine(rows, PLANS, {}, "2026-01", "2026-01", as_of="2026-02-01T00:00:00")
    assert res.bridge[0]["closing"] == 5000 and res.rejects == []


def test_missing_fx_rate_fails_loudly(engine):
    rows = [ev("1", "a", "s", "start", "2026-01-02", "euro_m", 1)]
    with pytest.raises(ConfigError, match="2026-01/EUR"):
        engine(rows, PLANS, {("2025-12", "EUR"): 1_000_000}, "2026-01", "2026-01")


def test_empty_log_gives_zero_bridge(engine):
    res = engine([], PLANS, {}, "2026-01", "2026-02")
    assert [r["closing"] for r in res.bridge] == [0, 0]
    assert check_invariants(res) == []
