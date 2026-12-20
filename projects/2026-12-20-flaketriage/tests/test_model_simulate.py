import json
from collections import Counter

import numpy as np
import pytest

from flaketriage import model as M
from flaketriage.simulate import WorldConfig, simulate_world

from conftest import SAMPLES


def test_simulation_is_deterministic(tmp_path):
    cfg = WorldConfig(n_repos=1, n_commits=40)
    a = simulate_world(cfg, 3, tmp_path / "a").read_text()
    b = simulate_world(cfg, 3, tmp_path / "b").read_text()
    assert a == b
    assert (tmp_path / "a" / "repo-3-00" / "0010-1.xml").read_bytes() == \
        (tmp_path / "b" / "repo-3-00" / "0010-1.xml").read_bytes()


def test_world_has_all_causes_and_every_failure_is_labelled(small_world):
    _, truth, rows, _ = small_world
    all_rows = [r for rs in rows.values() for r in rs]
    causes = Counter(truth[(r.run_id, r.test_id)] for r in all_rows)
    assert set(causes) == {"flake", "infra", "regression"}
    assert len(all_rows) == len(truth)          # one feature row per attempt-1 failure
    assert all(r.retry_status is not None for r in all_rows)  # every failure was retried


def test_retry_labels_are_noisy_in_both_directions(small_world):
    _, truth, rows, _ = small_world
    all_rows = [r for rs in rows.values() for r in rs]
    y, proxy = M.truth_labels(all_rows, truth), M.retry_proxy_labels(all_rows)
    assert np.sum((y == 1) & (proxy == 0)) > 0   # intermittent regression passed retry
    assert np.sum((y == 0) & (proxy == 1)) > 0   # flake failed twice


def test_threshold_for_recall():
    y = np.array([1, 1, 1, 1, 0, 0])
    s = np.array([0.9, 0.8, 0.4, 0.2, 0.5, 0.1])
    assert M.threshold_for_recall(y, s, 0.75) == 0.4
    assert M.threshold_for_recall(y, s, 1.0) == 0.2
    op = M.operating_point(y, s, 0.4)
    assert op["regression_recall"] == 0.75 and op["missed_regressions"] == 1
    assert op["flakes_escalated"] == 1 and op["flakes_sent_to_rerun"] == 0.5


def test_model_beats_baselines_on_held_out_repo(small_world, trained_model):
    """Grouped split: the held-out repo was used only for the threshold; check ranking quality
    against every baseline on it. Average precision is a ranking metric, threshold-free."""
    _, truth, rows, _ = small_world
    tm = M.TrainedModel.load(trained_model)
    held = rows[sorted(rows)[3]]
    y = M.truth_labels(held, truth)
    ap_model = M.score_metrics(y, M.predict_proba(tm.model, held))["average_precision"]
    for name, fn in M.BASELINES.items():
        assert ap_model > M.score_metrics(y, fn(held))["average_precision"] + 0.1, name
    assert ap_model > 0.8


def test_model_file_rejects_feature_mismatch(trained_model, tmp_path):
    import joblib

    d = joblib.load(trained_model)
    d["features"] = ("something_else",)
    bad = tmp_path / "bad.joblib"
    joblib.dump(d, bad)
    with pytest.raises(ValueError, match="retrain"):
        M.TrainedModel.load(bad)


def test_sample_triage_verdicts(sample_db, trained_model):
    from flaketriage.service import triage_run

    expected = json.loads((SAMPLES / "expected" / "triage_shop-run-0024.json").read_text())
    got = triage_run(sample_db, M.TrainedModel.load(trained_model), "shop-run-0024")
    verdicts = lambda d: {r["test_id"]: r["verdict"] for r in d["results"]}  # noqa: E731
    assert verdicts(got) == verdicts(expected)
    reasons = lambda d: {r["test_id"]: r["reasons"] for r in d["results"]}  # noqa: E731
    assert reasons(got) == reasons(expected)
