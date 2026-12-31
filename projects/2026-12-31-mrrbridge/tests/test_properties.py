"""Both engines on random messy logs: agreement, tie-out, order independence."""

import random
from collections import Counter

import pytest

from mrrbridge.loaders import ConfigError, read_fx, read_plans
from mrrbridge.model import CATEGORIES
from mrrbridge.reference import run_reference
from mrrbridge.report import check_invariants, restatement
from mrrbridge.sql_engine import run_sql
from mrrbridge.synth import synth_events, write_synthetic


@pytest.fixture(scope="module", params=[1, 2, 3, 4, 5])
def dataset(request, tmp_path_factory):
    out = tmp_path_factory.mktemp(f"syn{request.param}")
    write_synthetic(out, customers=120, seed=request.param)
    plans, rates = read_plans(out / "plans.csv"), read_fx(out / "fx.csv")
    events = synth_events(120, request.param)
    return events, plans, rates


def test_engines_agree_exactly(dataset):
    events, plans, rates = dataset
    a = run_sql(events, plans, rates, "2025-12", "2026-06")
    b = run_reference(events, plans, rates, "2025-12", "2026-06")
    assert a.rejects == b.rejects
    assert a.movements == b.movements
    assert a.bridge == b.bridge
    # guard against agreeing on something trivial
    assert {r[2] for r in a.rejects} >= {"superseded_duplicate", "bad_effective_date",
                                         "unknown_plan", "subscription_customer_conflict"}
    used = Counter(m[2] for m in a.movements)
    assert all(used[c] > 0 for c in CATEGORIES)
    assert any(r["fx"] != 0 for r in a.bridge)


def test_bridge_ties_out(dataset):
    events, plans, rates = dataset
    assert check_invariants(run_sql(events, plans, rates, "2025-12", "2026-06")) == []


def test_input_order_does_not_change_the_numbers(dataset):
    events, plans, rates = dataset
    base = run_sql(events, plans, rates, "2026-01", "2026-06")
    shuffled = list(events)
    random.Random(99).shuffle(shuffled)
    again = run_sql(shuffled, plans, rates, "2026-01", "2026-06")
    assert again.bridge == base.bridge and again.movements == base.movements
    assert Counter(r[2] for r in again.rejects) == Counter(r[2] for r in base.rejects)


def test_subranges_agree_with_the_full_run(dataset):
    events, plans, rates = dataset
    full = {r["month"]: r for r in run_sql(events, plans, rates, "2025-12", "2026-06").bridge}
    for r in run_sql(events, plans, rates, "2026-03", "2026-04").bridge:
        assert r == full[r["month"]]


def test_restatement_only_touches_months_affected_by_late_events(dataset):
    events, plans, rates = dataset
    cutoff = "2026-04-05T00:00:00"
    pub = run_sql(events, plans, rates, "2026-01", "2026-03", as_of=cutoff)
    cur = run_sql(events, plans, rates, "2026-01", "2026-03")
    late = [e for e in events if e["ingested_at"] > cutoff and e["effective_date"] <= "2026-03-31"]
    diffs = restatement(pub, cur)
    if not late:
        assert diffs == []
    first_late = min((e["effective_date"][:7] for e in late), default="9999-12")
    assert all(month >= first_late for month, *_ in diffs)


def test_missing_rate_detected(dataset):
    events, plans, rates = dataset
    trimmed = {k: v for k, v in rates.items() if k != ("2026-02", "EUR")}
    with pytest.raises(ConfigError):
        run_sql(events, plans, trimmed, "2026-01", "2026-03")
