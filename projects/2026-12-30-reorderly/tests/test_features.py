import math

import numpy as np
import pandas as pd
import pytest

from reorderly.features import (
    ALL_FEATURES,
    ItemStats,
    Order,
    build_examples,
    candidate_features,
    item_stats,
    load_histories,
    strip_targets,
)
from reorderly.simulate import SimConfig, simulate


def O(n, day, *items):
    return Order(n, day, frozenset(items))


HIST = [O(1, 0, 1, 2), O(2, 7, 1), O(3, 14, 1, 3), O(4, 20, 2), O(5, 28, 1)]


def test_hand_computed_features():
    df = candidate_features(HIST, 35, ItemStats(median_interval={1: 7.0}, reorder_prob={1: 0.8})).set_index("item_id")
    assert list(df.index) == [1, 2, 3]
    one = df.loc[1]
    assert one.ui_cnt == 4 and one.ui_rate == pytest.approx(0.8)
    assert one.ui_orders_since_last == 1          # bought in the previous order
    assert one.ui_days_since_last == 7
    assert one.ui_median_interval == 7.0           # intervals 7, 7, 14
    assert one.ui_cycle_ratio == pytest.approx(1.0)
    assert one.ui_last5_rate == pytest.approx(4 / 5)
    assert one.g_cycle_ratio == pytest.approx(1.0) and one.g_reorder_prob == 0.8
    two = df.loc[2]
    assert two.ui_median_interval == 20 and two.ui_orders_since_last == 2
    assert two.ui_days_since_last == 15 and math.isnan(two.ui_interval_cv)
    three = df.loc[3]
    assert math.isnan(three.ui_median_interval) and math.isnan(three.g_reorder_prob)
    assert three.ui_first_age == 3 and three.ui_rate_since_first == pytest.approx(1 / 3)
    # user part: gaps 7,7,6,8 ; new items in orders 2..5: 0,1,0,0
    assert one.u_mean_gap == 7.0 and one.u_days_since_prior == 7 and one.u_gap_ratio == 1.0
    assert one.u_new_item_rate == pytest.approx(0.25)
    assert set(ALL_FEATURES) <= set(df.columns)


def test_rejects_upcoming_order_before_history():
    with pytest.raises(ValueError):
        candidate_features(HIST, 27, ItemStats())
    with pytest.raises(ValueError):
        candidate_features([], 3, ItemStats())


def test_item_stats_hand_example():
    hist = {
        0: [O(1, 0, 1), O(2, 5, 1, 2), O(3, 9, 1)],
        1: [O(1, 0, 1, 2), O(2, 10, 3)],
    }
    st = item_stats(hist, prior_strength=0.0)
    # item 1: purchases not in a last order: u0 x2, u1 x1 -> 3; followed: u0 x2 -> 2/3
    assert st.reorder_prob[1] == pytest.approx(2 / 3)
    assert st.reorder_prob[2] == pytest.approx(0.0)
    assert 3 not in st.reorder_prob                 # only ever in a last order
    assert st.median_interval[1] == pytest.approx(4.5)
    assert st.log_buyers[1] == pytest.approx(math.log1p(2))


def test_features_never_read_future_orders():
    """Deleting every order from the target onwards must not change a single feature."""
    t = simulate(SimConfig(n_users=60, seed=3))
    hist = load_histories(t["orders"], t["order_items"])
    users = sorted(hist)
    stats = item_stats(strip_targets(hist, users, 3))
    full, truth = build_examples(hist, users, stats, n_targets=3)
    for (u, num) in list(truth)[:40]:
        cut = {u: [o for o in hist[u] if o.order_number <= num]}
        # the target order itself is kept only so build_examples can label it
        part, _ = build_examples(cut, [u], stats, n_targets=1)
        a = full[(full.user_id == u) & (full.order_number == num)].reset_index(drop=True)
        pd.testing.assert_frame_equal(a, part)


def test_labels_and_truth_match_target_basket():
    t = simulate(SimConfig(n_users=30, seed=1))
    hist = load_histories(t["orders"], t["order_items"])
    stats = item_stats(hist)
    df, truth = build_examples(hist, sorted(hist), stats, n_targets=2)
    for (u, num), basket in truth.items():
        g = df[(df.user_id == u) & (df.order_number == num)]
        prior = set().union(*[o.items for o in hist[u] if o.order_number < num])
        assert set(g.item_id) == prior
        assert set(g.loc[g.label == 1, "item_id"]) == basket & prior


def test_load_histories_rejects_time_travel():
    orders = pd.DataFrame({"order_id": [1, 2], "user_id": [0, 0], "order_number": [1, 2], "day": [5, 3]})
    items = pd.DataFrame({"order_id": [1, 2], "item_id": [10, 11]})
    with pytest.raises(ValueError):
        load_histories(orders, items)
