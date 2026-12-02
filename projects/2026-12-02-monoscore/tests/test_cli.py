import json
from pathlib import Path

import pandas as pd

from monoscore.cli import main

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


def test_score_sample_matches_expected(tmp_path):
    out = tmp_path / "scored.csv"
    assert main(["score", "--model", str(SAMPLES / "scorecard.json"), "--input",
                 str(SAMPLES / "applicants.csv"), "--out", str(out)]) == 0
    got = pd.read_csv(out, keep_default_na=False)
    exp = pd.read_csv(SAMPLES / "expected_scored.csv", keep_default_na=False)
    pd.testing.assert_frame_equal(got, exp)
    assert (got.loc[got.decision == "approve", "reason_codes"] == "").all()
    assert (got.loc[got.decision == "decline", "reason_codes"] != "").all()


def test_sample_model_is_reproducible_from_seed(tmp_path):
    data, model = tmp_path / "train.csv", tmp_path / "m.json"
    assert main(["generate", "--rows", "30000", "--seed", "7", "--out", str(data)]) == 0
    assert main(["train", "--data", str(data), "--out", str(model)]) == 0
    assert _close(json.loads(model.read_text()), json.loads((SAMPLES / "scorecard.json").read_text()))


def _close(a, b, tol=1e-6):
    """Structural equality with float tolerance (solver output may differ in the last bits)."""
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_close(a[k], b[k], tol) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_close(x, y, tol) for x, y in zip(a, b))
    if isinstance(a, float) or isinstance(b, float):
        return abs(a - b) <= tol * max(1.0, abs(b))
    return a == b


def test_invalid_input_exits_2(tmp_path, capsys):
    bad = tmp_path / "bad.csv"
    df = pd.read_csv(SAMPLES / "applicants.csv", dtype=str)
    df.loc[2, "dti"] = "abc"
    df.to_csv(bad, index=False)
    assert main(["score", "--model", str(SAMPLES / "scorecard.json"), "--input", str(bad)]) == 2
    assert "row 2: dti='abc' is not numeric" in capsys.readouterr().err


def test_table_prints(capsys):
    assert main(["table", "--model", str(SAMPLES / "scorecard.json")]) == 0
    out = capsys.readouterr().out
    assert "missing (own_bin)" in out and "cutoff" in out
