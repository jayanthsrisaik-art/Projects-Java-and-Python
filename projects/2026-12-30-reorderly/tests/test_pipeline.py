import numpy as np
import pandas as pd
import pytest

from reorderly.cli import main
from reorderly.evaluate import run_seed, split_users
from reorderly.features import load_histories
from reorderly.simulate import SimConfig, simulate


def test_simulator_is_deterministic_and_valid():
    a = simulate(SimConfig(n_users=40, seed=5))
    b = simulate(SimConfig(n_users=40, seed=5))
    for k in a:
        pd.testing.assert_frame_equal(a[k], b[k])
    o, oi = a["orders"], a["order_items"]
    assert oi.groupby("order_id").size().min() >= 1
    assert set(oi.order_id) == set(o.order_id)
    assert not oi.duplicated().any()
    load_histories(o, oi)  # raises if days go backwards


def test_split_is_disjoint_and_reproducible():
    users = range(1000)
    f, v, t = split_users(users, 4)
    assert len(set(f) | set(v) | set(t)) == 1000
    assert not (set(f) & set(t)) and not (set(v) & set(t)) and not (set(f) & set(v))
    assert (f, v, t) == split_users(users, 4)
    assert len(t) == 300 and len(v) == 140


@pytest.fixture(scope="module")
def small_run():
    return run_seed(0, 600)


def test_model_beats_baselines_and_stays_under_ceiling(small_run):
    m = small_run["methods"]
    best = m["gbm+expected_f1"]["f1"]
    assert best > m["frequent_top_k"]["f1"] > m["last_basket"]["f1"]
    assert small_run["gbm_ef1_minus_frequent"]["ci95"][0] > 0
    assert all(v["f1"] <= m["oracle_repeat_items"]["f1"] for v in m.values())
    assert small_run["classifier"]["gbm"]["roc_auc"] > 0.85


def test_cli_train_predict_on_samples(tmp_path):
    model = tmp_path / "m.pkl"
    out = tmp_path / "pred.csv"
    assert main(["train", "--data", "samples/history", "--out", str(model)]) == 0
    assert main(["predict", "--model", str(model), "--data", "samples/history",
                 "--next", "samples/next_orders.csv", "--out", str(out)]) == 0
    got = pd.read_csv(out, dtype={"predicted_items": str, "frequent_top_k": str})
    exp = pd.read_csv("samples/expected_predictions.csv", dtype={"predicted_items": str, "frequent_top_k": str})
    assert list(got.user_id) == list(exp.user_id)
    # the history-only baseline is deterministic
    assert list(got.frequent_top_k) == list(exp.frequent_top_k)
    hist = load_histories(pd.read_csv("samples/history/orders.csv"), pd.read_csv("samples/history/order_items.csv"))
    jacc = []
    for g, e in zip(got.itertuples(), exp.itertuples()):
        pred = set(map(int, g.predicted_items.split()))
        assert pred and pred <= set().union(*[o.items for o in hist[g.user_id]])
        ref = set(map(int, e.predicted_items.split()))
        jacc.append(len(pred & ref) / len(pred | ref))
    # model output may shift slightly across scikit-learn versions; it must stay close
    assert np.mean(jacc) >= 0.6
