import numpy as np
import pandas as pd

from failwarn.cli import main


def test_train_and_score_reproduce_sample_outputs(tmp_path, samples_dir):
    model = tmp_path / "model.pkl"
    assert main(["train", "--data", str(samples_dir / "fleet"), "--model", str(model)]) == 0
    risk_out, alerts_out = tmp_path / "risk.csv", tmp_path / "alerts.csv"
    assert main(["score", "--data", str(samples_dir / "fleet"), "--model", str(model),
                 "--out", str(risk_out), "--alerts-out", str(alerts_out)]) == 0
    got, want = pd.read_csv(risk_out), pd.read_csv(samples_dir / "expected_risk.csv")
    assert list(got.columns) == list(want.columns)
    assert got["machine_id"].tolist() == want["machine_id"].tolist()
    assert np.allclose(got["risk"], want["risk"], atol=1e-6)
    pd.testing.assert_frame_equal(pd.read_csv(alerts_out),
                                  pd.read_csv(samples_dir / "expected_alerts.csv"),
                                  check_exact=False, atol=1e-6)


def test_simulate_then_score_as_of(tmp_path):
    d = tmp_path / "fleet"
    assert main(["simulate", "--machines", "30", "--days", "330", "--seed", "11",
                 "--out", str(d)]) == 0
    model = tmp_path / "m.pkl"
    assert main(["train", "--data", str(d), "--model", str(model), "--budget", "3"]) == 0
    out = tmp_path / "r.csv"
    assert main(["score", "--data", str(d), "--model", str(model), "--out", str(out),
                 "--as-of", "2025-10-01"]) == 0
    r = pd.read_csv(out)
    assert len(r) == 30 and (r["date"] <= "2025-10-01").all()
    assert r["risk"].between(0, 1).all()
    assert r["risk"].is_monotonic_decreasing
