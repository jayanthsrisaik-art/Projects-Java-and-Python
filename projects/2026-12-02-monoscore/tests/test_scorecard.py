import json

import numpy as np
import pandas as pd
import pytest

from monoscore.contract import BY_NAME, FEATURE_NAMES
from monoscore.evaluate import monotonicity, probe_grid
from monoscore.models import ScorecardModel
from monoscore.scorecard import Scorecard


def test_coefficients_negative_and_dropped_features_explained(scorecard):
    assert scorecard.features
    assert all(c < 0 for c in scorecard.coef.values())
    for n, why in scorecard.dropped.items():
        assert n in FEATURE_NAMES and why
    assert set(scorecard.features) | set(scorecard.dropped) == set(FEATURE_NAMES)


def test_score_is_monotone_in_every_feature(scorecard, split):
    _, test = split
    m = ScorecardModel()
    m.sc = scorecard
    res = monotonicity(m, test.head(60), probe_grid(split[0]))
    assert res["violating_curves"] == 0.0


def test_scaling_matches_base_odds_and_pdo(scorecard):
    sc = scorecard
    # a score equal to base_score means base_odds good:bad
    log_odds = (sc.base_score - sc.offset) / sc.factor
    assert np.isclose(np.exp(log_odds), sc.base_odds)
    assert np.isclose(sc.factor * np.log(2), sc.pdo)


def test_pd_and_score_agree(scorecard, split):
    _, test = split
    s, p = scorecard.score(test), scorecard.predict_pd(test)
    assert np.all(np.diff(p[np.argsort(s)]) <= 1e-12)  # higher score never means higher PD
    assert np.allclose(np.log((1 - p) / p), (s - scorecard.offset) / scorecard.factor)


def test_reasons_are_the_largest_point_losses(scorecard, split):
    _, test = split
    rows = test.head(200)
    lost = scorecard.points_lost(rows)
    assert (lost.to_numpy() >= -1e-9).all()
    for (_, l), r in zip(lost.iterrows(), scorecard.reasons(rows, k=3)):
        expected = [n for n in l.sort_values(ascending=False, kind="stable").index[:3] if l[n] >= 0.5]
        assert r == expected


def test_best_possible_applicant_gets_no_reasons(scorecard):
    best = {}
    for n in FEATURE_NAMES:
        d = BY_NAME[n].direction
        best[n] = [0.0 if d > 0 else 1e7]
    assert scorecard.reasons(pd.DataFrame(best)) == [[]]


def test_missing_credit_history_costs_points(scorecard):
    a = {n: [v] for n, v in dict(annual_income=60000, dti=20, revolving_utilization=0.4, delinquencies_2y=0,
                                credit_history_months=120, inquiries_6m=1, loan_amount=10000,
                                employment_years=4).items()}
    full = pd.DataFrame(a)
    thin = full.assign(credit_history_months=np.nan)
    assert scorecard.score(thin)[0] < scorecard.score(full)[0]


def test_save_load_roundtrip(scorecard, split, tmp_path):
    _, test = split
    path = tmp_path / "m.json"
    scorecard.save(path)
    again = Scorecard.load(path)
    assert np.allclose(again.score(test), scorecard.score(test), atol=1e-6)
    d = json.loads(path.read_text())
    d["schema_version"] = 99
    with pytest.raises(ValueError, match="schema"):
        Scorecard.from_dict(d)
    d["schema_version"] = 1
    d["features"] = d["features"] + ["collections_calls_90d"]
    with pytest.raises(ValueError, match="outside the contract"):
        Scorecard.from_dict(d)


def test_cutoff_approves_configured_share_of_training(scorecard, split):
    train, _ = split
    rate = (scorecard.score(train) >= scorecard.cutoff).mean()
    assert abs(rate - scorecard.approval_rate) < 0.01
