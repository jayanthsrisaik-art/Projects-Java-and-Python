import numpy as np

from payband.model import BackoffMedian, SalaryModel, jobs_frame, metrics


def test_targets_only_from_point_salaries(small_world):
    _, _, conn = small_world
    df = jobs_frame(conn)
    assert set(df.loc[df["labeled"], "salary_kind"]) <= {"range", "single"}
    assert df.loc[~df["labeled"], "y"].isna().all()


def test_model_beats_baselines_on_held_out_jobs(small_world, tmp_path):
    _, _, conn = small_world
    df = jobs_frame(conn)
    lab = df[df["labeled"]].reset_index(drop=True)
    test = np.random.default_rng(0).random(len(lab)) < 0.25
    tr, te = lab[~test], lab[test]
    m = SalaryModel().fit(tr)
    p = m.predict(te)
    ours = metrics(te["y"].to_numpy(), np.log(p["p50"].to_numpy()), p["lo"].to_numpy(), p["hi"].to_numpy())
    backoff = metrics(te["y"].to_numpy(), BackoffMedian().fit(tr).predict_log(te))
    glob = metrics(te["y"].to_numpy(), np.full(len(te), tr["y"].median()))
    assert ours["mdape"] < backoff["mdape"] < glob["mdape"]
    assert 0.65 <= ours["coverage"] <= 0.97
    assert (p["lo"] <= p["p50"]).all() and (p["p50"] <= p["hi"]).all()
    # never trained on test rows
    assert m.n_train + m.n_calib == len(tr)

    path = tmp_path / "m.pkl"
    m.save(path)
    again = SalaryModel.load(path).predict(te)
    assert np.allclose(again["p50"], p["p50"])


def test_metrics_math():
    y = np.log(np.array([100.0, 100.0]))
    yp = np.log(np.array([110.0, 95.0]))
    r = metrics(y, yp, np.array([90.0, 101.0]), np.array([120.0, 130.0]))
    assert r["mdape"] == 0.075 and r["within_10pct"] == 1.0 and r["coverage"] == 0.5
