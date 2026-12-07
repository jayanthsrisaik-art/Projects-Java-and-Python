from collections import Counter

import pytest

from skewjoin.data import factdim, factfact, uniform
from skewjoin.execute import HashRouter, PlanRouter, run_join
from skewjoin.plan import Plan, build_plan, profile, profile_pair
from skewjoin.table import Table


def test_profile_exact_and_deterministic():
    t = Table("t", ["k"], [("a",)] * 50 + [("b",)] * 5 + [(None,)] * 3)
    p = profile(t, "k", 1.0)
    assert p.rows == 58 and p.null_rows == 3
    assert p.sample_counts == Counter({"a": 50, "b": 5})
    s1, s2 = profile(t, "k", 0.3, seed=4), profile(t, "k", 0.3, seed=4)
    assert s1.sample_counts == s2.sample_counts
    with pytest.raises(ValueError):
        profile(t, "k", 0.0)


def test_exact_pass_recovers_rare_side_of_hot_key():
    # 'h' is hot on the left but has exactly one dimension row on the right.
    left = Table("l", ["k"], [("h",)] * 2000 + [(f"c{i}",) for i in range(2000)])
    right = Table("r", ["k"], [("h",)] + [(f"c{i}",) for i in range(2000)])
    lp, rp = profile_pair(left, "k", right, "k", sample_rate=0.05, seed=3)
    assert lp.est("h") == 2000 and rp.est("h") == 1
    lp2, rp2 = profile_pair(left, "k", right, "k", sample_rate=0.05, seed=3, exact_pass=False)
    assert rp2.est("h") in (0, 20)  # sample-only estimate is either missing or 20x off


def test_uniform_data_gets_no_hot_keys():
    left, lk, right, rk, jt = uniform(0)
    plan = build_plan(*profile_pair(left, lk, right, rk, 0.1, seed=1), 16, jt)
    assert plan.hot == {}


@pytest.mark.parametrize("make", [factdim, factfact])
def test_plan_beats_hash_and_estimate_is_close(make):
    left, lk, right, rk, jt = make(0)
    plan = build_plan(*profile_pair(left, lk, right, rk, 0.1, seed=1), 16, jt)
    planned = run_join(left, lk, right, rk, PlanRouter(plan))
    hashed = run_join(left, lk, right, rk, HashRouter(16, jt))
    assert planned.imbalance() < 1.25 < 2.5 < hashed.imbalance()
    assert abs(plan.est_max_work / planned.max_work() - 1) < 0.15
    for h in plan.hot.values():
        assert len(set(h.partitions)) == h.fragments >= 2


def test_lpt_spreads_two_hot_keys_across_partitions():
    left = Table("l", ["k"], [("a",)] * 400 + [("b",)] * 400 + [(f"c{i}",) for i in range(200)])
    right = Table("r", ["k"], [("a",), ("b",)] + [(f"c{i}",) for i in range(200)])
    plan = build_plan(*profile_pair(left, "k", right, "k", 1.0), 4, "inner")  # default ladder
    a, b = plan.hot["a"], plan.hot["b"]
    # each key cut in 2+, and the fragments together cover all partitions
    assert set(a.partitions) | set(b.partitions) == {0, 1, 2, 3}
    res = run_join(left, "k", right, "k", PlanRouter(plan))
    assert res.imbalance() < 1.1


def test_left_join_hot_on_right_is_left_unsplit_with_note():
    left = Table("l", ["k"], [("h",)] + [(f"c{i}",) for i in range(50)])
    right = Table("r", ["k"], [("h",)] * 500 + [(f"c{i}",) for i in range(50)])
    plan = build_plan(*profile_pair(left, "k", right, "k", 1.0), 4, "left", fragment_target=0.5)
    assert "h" not in plan.hot
    assert any("cannot split" in n for n in plan.notes)


def test_plan_json_roundtrip_and_validation():
    left, lk, right, rk, jt = factdim(1, n_orders=3000, n_customers=300)
    plan = build_plan(*profile_pair(left, lk, right, rk, 1.0), 8, jt)
    again = Plan.from_json(plan.to_json())
    assert again.hot.keys() == plan.hot.keys()
    assert again.est_partition_work == plan.est_partition_work
    broken = plan.to_json().replace('"partitions": 8', '"partitions": 2', 1)
    with pytest.raises(ValueError, match="out of range"):
        Plan.from_json(broken)


def test_bad_arguments():
    t = Table("t", ["k"], [("a",)])
    p = profile(t, "k", 1.0)
    with pytest.raises(ValueError):
        build_plan(p, p, 4, "full")
    with pytest.raises(ValueError):
        build_plan(p, p, 0, "inner")
    with pytest.raises(KeyError):
        profile(t, "missing", 1.0)
