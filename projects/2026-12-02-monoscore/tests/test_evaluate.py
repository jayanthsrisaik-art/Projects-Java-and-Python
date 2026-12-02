import numpy as np
import pandas as pd
import pytest

from monoscore.contract import FEATURE_NAMES
from monoscore.evaluate import bad_rate_at_approval, ks_stat, reason_quality, run_seed, to_markdown


def test_ks_and_bad_rate_helpers():
    y = np.array([0, 0, 0, 1, 1])
    assert ks_stat(y, np.array([0.1, 0.2, 0.3, 0.8, 0.9])) == 1.0
    assert bad_rate_at_approval(y, np.array([0.1, 0.2, 0.3, 0.8, 0.9]), rate=0.6) == 0.0
    assert bad_rate_at_approval(y, np.array([0.9, 0.8, 0.7, 0.1, 0.2]), rate=0.4) == 1.0


def test_reason_quality_of_truth_is_perfect_and_negatives_count_as_incoherent():
    rng = np.random.default_rng(0)
    t = pd.DataFrame(rng.random((50, len(FEATURE_NAMES))), columns=list(FEATURE_NAMES))
    q = reason_quality(t, t)
    assert q == {"top1_in_true_top2": 1.0, "precision_at_3": 1.0, "incoherent": 0.0}
    neg = t.copy()
    neg.iloc[:, 0] = -1.0
    assert reason_quality(neg, t)["incoherent"] == pytest.approx(1 / len(FEATURE_NAMES))


@pytest.fixture(scope="module")
def small_run():
    return run_seed(seed=4, rows=8000, probe_rows=40, reason_rows=200)


def test_constrained_models_never_violate(small_run):
    for m in ("raw_logit", "scorecard", "gbm_monotone"):
        assert small_run["models"][m]["monotonicity"]["violating_curves"] == 0.0
    assert small_run["reasons"]["scorecard_points_lost"]["incoherent"] == 0.0


def test_benchmark_numbers_are_sane(small_run):
    for m, r in small_run["models"].items():
        assert 0.5 < r["auc"] <= 1.0, m
        assert 0 <= r["brier"] < 0.25
    # the leakage demo must look "too good" — that is the point of including it
    leaky = small_run["models"]["gbm_leaky"]["auc"]
    assert leaky > max(r["auc"] for m, r in small_run["models"].items() if m != "gbm_leaky") + 0.1


def test_markdown_renders(small_run):
    md = to_markdown({"seeds": [4], "rows": 8000, "runs": [small_run],
                      "summary": {"models.scorecard.auc": {"mean": 0.7, "std": 0.0}}})
    assert "| scorecard | 0.700 ± 0.000" in md
