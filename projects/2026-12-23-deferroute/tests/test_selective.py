import math

import numpy as np
import pytest
from scipy.stats import beta, binom

from deferroute.selective import (
    aurc,
    binom_pvalue,
    candidate_thresholds,
    clopper_pearson_upper,
    ltt_threshold,
    min_selected,
    naive_threshold,
    risk_coverage_curve,
    apply_threshold,
)


def test_risk_coverage_curve_hand_example():
    conf = np.array([0.9, 0.8, 0.7, 0.6])
    correct = np.array([1, 0, 1, 1])
    cov, risk = risk_coverage_curve(conf, correct)
    assert cov.tolist() == [0.25, 0.5, 0.75, 1.0]
    assert risk.tolist() == pytest.approx([0.0, 0.5, 1 / 3, 0.25])
    assert aurc(conf, correct) == pytest.approx(0.25 * (0 + 0.5 + 1 / 3 + 0.25))


def test_risk_coverage_ties_are_order_independent():
    conf = np.array([0.9, 0.9, 0.5])
    a = risk_coverage_curve(conf, np.array([1, 0, 1]))
    b = risk_coverage_curve(conf[[1, 0, 2]], np.array([0, 1, 1]))
    assert a[0].tolist() == b[0].tolist() == [2 / 3, 1.0]
    assert a[1].tolist() == b[1].tolist()


def test_perfect_ranking_has_lower_aurc_than_reversed():
    correct = np.array([1] * 8 + [0] * 2)
    good = np.linspace(1, 0.1, 10)
    assert aurc(good, correct) < aurc(good[::-1], correct)


def test_clopper_pearson_matches_beta_quantile_and_edges():
    assert clopper_pearson_upper(3, 100, 0.1) == pytest.approx(beta.ppf(0.9, 4, 97))
    assert clopper_pearson_upper(0, 0, 0.1) == 1.0
    assert clopper_pearson_upper(5, 5, 0.1) == 1.0
    # zero errors: closed form 1 - delta^(1/n)
    assert clopper_pearson_upper(0, 50, 0.1) == pytest.approx(1 - 0.1 ** (1 / 50))


def test_binom_pvalue_and_min_selected():
    assert binom_pvalue(2, 100, 0.05) == pytest.approx(binom.cdf(2, 100, 0.05))
    n = min_selected(0.05, 0.1)
    assert binom_pvalue(0, n, 0.05) <= 0.1 < binom_pvalue(0, n - 1, 0.05)
    assert n == math.ceil(math.log(0.1) / math.log(0.95))


def test_candidate_thresholds_are_label_free_and_decreasing():
    conf = np.linspace(0.01, 1.0, 100)
    taus = candidate_thresholds(conf, [0.3, 0.5, 1.0])
    assert taus == pytest.approx([conf[70], conf[50], conf[0]])
    with pytest.raises(ValueError):
        candidate_thresholds(conf, [0.5, 0.3])


def _synthetic(n, seed):
    """Scores where P(correct | s) = s, a calibrated classifier."""
    rng = np.random.default_rng(seed)
    s = rng.uniform(0.5, 1.0, n)
    return s, (rng.uniform(size=n) < s).astype(int)


def test_ltt_controls_true_risk_on_calibrated_scores():
    alpha, delta = 0.1, 0.1
    # True risk of threshold t for s~U(0.5,1), P(err|s)=1-s:  (1 - t) / 2.
    violations = 0
    trials = 300
    for seed in range(trials):
        s, c = _synthetic(800, seed)
        ch = ltt_threshold(s, c, alpha, delta)
        if ch.tau is not None and (1 - ch.tau) / 2 > alpha:
            violations += 1
    assert violations / trials <= delta  # measured: well below delta


def test_naive_threshold_violates_more_often_than_ltt():
    alpha = 0.1
    v_naive = v_ltt = 0
    for seed in range(200):
        s, c = _synthetic(400, seed)
        n = naive_threshold(s, c, alpha)
        l = ltt_threshold(s, c, alpha, 0.1)
        v_naive += n.tau is not None and (1 - n.tau) / 2 > alpha
        v_ltt += l.tau is not None and (1 - l.tau) / 2 > alpha
    assert v_naive > v_ltt
    assert v_naive / 200 > 0.2


def test_ltt_returns_none_when_nothing_is_safe():
    s = np.linspace(0.5, 1, 500)
    c = np.zeros(500, dtype=int)
    ch = ltt_threshold(s, c, 0.05, 0.1)
    assert ch.tau is None and ch.coverage == 0.0
    assert apply_threshold(s, c, None)["coverage"] == 0.0


def test_ltt_all_correct_reaches_full_coverage():
    s = np.linspace(0.3, 1, 1000)
    ch = ltt_threshold(s, np.ones(1000, dtype=int), 0.05, 0.1)
    assert ch.coverage == 1.0 and ch.errors == 0
    assert ch.risk_upper_bound <= 0.05


def test_ltt_stops_at_first_failure_even_if_later_points_pass():
    # Low-confidence region is perfect but a band in the middle is bad: the scan must stop at the band.
    s = np.linspace(1.0, 0.0, 1000, endpoint=False)
    c = np.ones(1000, dtype=int)
    c[400:500] = 0  # coverage 40%-50% are all errors
    ch = ltt_threshold(s, c, 0.05, 0.1)
    assert ch.tau is not None
    assert ch.coverage <= 0.42


def test_invalid_args():
    with pytest.raises(ValueError):
        ltt_threshold([0.5], [1], 0, 0.1)
    with pytest.raises(ValueError):
        risk_coverage_curve([], [])
