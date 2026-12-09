from pathlib import Path

import pandas as pd

from sumcast.cli import main

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


def test_forecast_reproduces_expected_sample(tmp_path, capsys):
    out = tmp_path / "fc.csv"
    assert main(["forecast", "--input", str(SAMPLES / "sales.csv"), "--out", str(out)]) == 0
    got = pd.read_csv(out)
    exp = pd.read_csv(SAMPLES / "expected_forecast.csv")
    pd.testing.assert_frame_equal(got[["date", "level", "node"]], exp[["date", "level", "node"]])
    pd.testing.assert_series_equal(got["forecast"], exp["forecast"], rtol=1e-6, atol=1e-2)
    # the written forecasts add up: total == sum of regions == sum of stores, per day
    f = got.pivot(index="date", columns="node", values="forecast")
    stores = got.loc[got.level == "store", "node"].unique()
    regions = got.loc[got.level == "region", "node"].unique()
    assert (f["total"] - f[stores].sum(axis=1)).abs().max() < 0.01
    assert (f["total"] - f[regions].sum(axis=1)).abs().max() < 0.01
    assert (got["forecast"] >= 0).all()
    assert '"reconciled_coherence_gap": 0.0' in capsys.readouterr().out


def test_generate_and_backtest(tmp_path, capsys):
    data = tmp_path / "s.csv"
    assert main(["generate", "--seed", "1", "--days", "560", "--stores", "2,2", "--out", str(data)]) == 0
    assert len(pd.read_csv(data)) == 560 * 4
    assert main(["backtest", "--input", str(data), "--test-days", "56", "--json", str(tmp_path / "r.json")]) == 0
    out = capsys.readouterr().out
    assert "mint_shrink" in out and "top_down" in out


def test_bad_input_exits_2(tmp_path, capsys):
    bad = tmp_path / "bad.csv"
    bad.write_text("date,region,store,sales\n2024-01-01,a,s1,-3\n")
    assert main(["forecast", "--input", str(bad), "--out", str(tmp_path / "x.csv")]) == 2
    assert "non-negative" in capsys.readouterr().err
    assert main(["forecast", "--input", str(tmp_path / "missing.csv"), "--out", "x"]) == 2


def test_backtest_reproduces_expected_sample(capsys):
    assert main(["backtest", "--input", str(SAMPLES / "sales.csv")]) == 0
    got = capsys.readouterr().out.strip().splitlines()
    exp = (SAMPLES / "expected_backtest.txt").read_text().strip().splitlines()
    assert got == exp
