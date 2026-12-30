import numpy as np
import pytest

from reorderly.features import Order
from reorderly.model import (
    expected_f1_curve,
    f1,
    frequent_top_k,
    last_basket,
    precision_recall,
    select_expected_f1,
    select_threshold,
)


def O(n, day, *items):
    return Order(n, day, frozenset(items))


def test_f1_edge_cases():
    assert f1({1, 2}, {2, 3}) == pytest.approx(0.5)
    assert f1(set(), set()) == 1.0
    assert f1(set(), {1}) == 0.0
    assert f1({1}, {2}) == 0.0
    assert precision_recall([1, 2, 3, 4], {1, 5}) == (0.25, 0.5)


def test_expected_f1_curve_matches_formula():
    p = [0.9, 0.2, 0.6]
    curve = expected_f1_curve(p, expected_new=1.0)
    total = 1.7 + 1.0
    assert curve == pytest.approx([2 * 0.9 / (1 + total), 2 * 1.5 / (2 + total), 2 * 1.7 / (3 + total)])


def test_expected_f1_selection_size_follows_probabilities():
    items = [10, 11, 12, 13]
    assert select_expected_f1(items, [0.95, 0.9, 0.85, 0.8]) == [10, 11, 12, 13]
    assert select_expected_f1(items, [0.9, 0.05, 0.04, 0.03]) == [10]
    assert select_expected_f1(items, [0.01, 0.02, 0.5, 0.03]) == [12]   # never empty
    # adding an item with probability p helps iff p > S_k / (k + D), where D is
    # the expected basket size; more expected never-bought items raise D, lower
    # that bar and so can only grow the selected set
    small = select_expected_f1(items, [0.9, 0.5, 0.35, 0.2], expected_new=0.0)
    large = select_expected_f1(items, [0.9, 0.5, 0.35, 0.2], expected_new=10.0)
    assert set(small) < set(large) and small == [10, 11]
    assert select_expected_f1([], []) == []


def test_expected_f1_beats_fixed_k_in_simulation():
    """When labels really are independent Bernoulli(p), E-F1 selection beats always-top-3."""
    rng = np.random.default_rng(0)
    gain = []
    for _ in range(3000):
        p = rng.beta(0.6, 1.5, size=12)
        y = rng.random(12) < p
        if not y.any():
            continue
        items = list(range(12))
        truth = {i for i in items if y[i]}
        ef1 = select_expected_f1(items, p)
        top3 = list(np.argsort(-p)[:3])
        gain.append(f1(ef1, truth) - f1(top3, truth))
    assert np.mean(gain) > 0.01


def test_threshold_selection_falls_back_to_top_item():
    assert select_threshold([1, 2, 3], [0.6, 0.2, 0.7], 0.5) == [1, 3]
    assert select_threshold([1, 2, 3], [0.1, 0.2, 0.15], 0.5) == [2]


def test_baselines():
    hist = [O(1, 0, 1, 2, 3), O(2, 5, 1, 4), O(3, 9, 2, 4, 5)]
    assert last_basket(hist) == [2, 4, 5]
    # median basket 3; counts 1:2, 2:2, 4:2 ; tie broken by recency (2,4 last seen in order 3, then 1)
    assert frequent_top_k(hist) == [1, 2, 4]
    hist2 = hist + [O(4, 12, 1)]
    # median basket of [3,2,3,1] = 2.5 -> round -> 2 ; counts 1:3, 2:2, 4:2 ; 4 more recent? both idx 2 -> item id
    assert frequent_top_k(hist2) == [1, 2]
