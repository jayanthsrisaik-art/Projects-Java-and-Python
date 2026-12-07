"""Every routing strategy must produce exactly the rows SQLite produces."""
import random
from collections import Counter

import pytest

from skewjoin.execute import (BlanketSaltRouter, BroadcastRouter, HashRouter, PlanRouter,
                              run_join)
from skewjoin.oracle import sqlite_join
from skewjoin.plan import HotKey, Plan, build_plan, profile_pair
from skewjoin.table import Table


def random_tables(seed, n_left=300, n_right=120, n_keys=12, null_share=0.2):
    rng = random.Random(seed)
    weights = [1 / (i + 1) ** 1.3 for i in range(n_keys)]
    keys = [f"k{i}" for i in range(n_keys)]

    def key():
        return None if rng.random() < null_share else rng.choices(keys, weights)[0]

    left = Table("l", ["id", "k", "v"], [(f"L{i}", key(), str(rng.randint(0, 9))) for i in range(n_left)])
    # right keys include some that never appear on the left and vice versa
    right = Table("r", ["k", "id", "w"],
                  [(key() if rng.random() < 0.9 else f"only_r{i}", f"R{i}", str(i)) for i in range(n_right)])
    return left, right


def rows_of(res):
    return Counter(res.rows)


@pytest.mark.parametrize("seed", range(6))
@pytest.mark.parametrize("join", ["inner", "left"])
def test_all_routers_match_sqlite(seed, join):
    left, right = random_tables(seed)
    _, _, ref = sqlite_join(left, "k", right, "k", join, materialize=True)
    lp, rp = profile_pair(left, "k", right, "k", sample_rate=0.3, seed=seed, min_sample=2)
    plan = build_plan(lp, rp, 5, join)
    routers = [HashRouter(5, join), BlanketSaltRouter(5, join, 3), BroadcastRouter(5, join),
               PlanRouter(plan)]
    for router in routers:
        res = run_join(left, "k", right, "k", router, materialize=True)
        assert rows_of(res) == Counter(ref), router.name
        assert res.output_rows == len(ref)


def test_plan_actually_splits_in_random_case():
    left, right = random_tables(0)
    lp, rp = profile_pair(left, "k", right, "k", sample_rate=1.0)
    plan = build_plan(lp, rp, 5, "inner")
    assert plan.hot, "the heaviest Zipf key should be split"


def test_inner_join_split_right_side_is_correct():
    # one hot key, right side much bigger -> planner should split the right side
    left = Table("l", ["k", "a"], [("h", f"a{i}") for i in range(3)] + [("c", "x")])
    right = Table("r", ["k", "b"], [("h", f"b{i}") for i in range(400)] + [("c", "y")])
    lp, rp = profile_pair(left, "k", right, "k", sample_rate=1.0)
    plan = build_plan(lp, rp, 4, "inner")
    assert plan.hot["h"].split_side == "right"
    res = run_join(left, "k", right, "k", PlanRouter(plan), materialize=True)
    _, _, ref = sqlite_join(left, "k", right, "k", "inner", materialize=True)
    assert rows_of(res) == Counter(ref)
    assert res.output_rows == 3 * 400 + 1


def test_left_join_never_splits_right_and_why():
    left = Table("l", ["k", "a"], [("h", "a0"), ("h", "a1"), ("z", "lonely")])
    right = Table("r", ["k", "b"], [("h", f"b{i}") for i in range(300)])
    lp, rp = profile_pair(left, "k", right, "k", sample_rate=1.0)
    plan = build_plan(lp, rp, 4, "left")
    assert all(h.split_side == "left" for h in plan.hot.values())

    bad = Plan(4, "left", 1.0, 1.0, hot={"h": HotKey("h", 2, 2, "right", [0, 1, 2], 8, 4, 4)})
    with pytest.raises(ValueError, match="cannot split the right side"):
        PlanRouter(bad)

    # Bypass validation to show the bug the rule prevents: left rows get replicated
    # to partitions holding only some of their matches -> spurious NULL rows.
    class UnsafeRouter(PlanRouter):
        def __init__(self, plan):
            HashRouter.__init__(self, plan.partitions, plan.join_type)
            self.plan = plan
    small_right = Table("r", ["k", "b"], [("h", "b0"), ("h", "b1")])  # fewer rows than fragments
    res = run_join(left, "k", small_right, "k", UnsafeRouter(bad), materialize=True)
    _, _, ref = sqlite_join(left, "k", small_right, "k", "left", materialize=True)
    assert rows_of(res) != Counter(ref)
    assert sum(1 for r in res.rows if r[0] == "h" and r[2] is None) > 0


def test_null_keys_never_match_and_are_kept_only_on_preserved_side():
    left = Table("l", ["k"], [(None,), (None,), ("a",)])
    right = Table("r", ["k"], [(None,), ("a",)])
    for router in (HashRouter(3, "left"), BroadcastRouter(3, "left")):
        res = run_join(left, "k", right, "k", router, materialize=True)
        assert sorted(res.rows, key=str) == sorted([(None, None), (None, None), ("a", "a")], key=str)
    res = run_join(left, "k", right, "k", HashRouter(3, "inner"), materialize=True)
    assert res.rows == [("a", "a")]
    assert res.shuffled_rows == 2  # NULL rows dropped before the shuffle
