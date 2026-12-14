import json
from datetime import date

import pytest

from fiscalcal import experiment
from fiscalcal.calendar import CalendarConfig
from fiscalcal.cli import main
from conftest import ROOT


@pytest.fixture(scope="module")
def small_bench():
    return experiment.run(CalendarConfig(), seeds=[3], n_stores=8,
                          start=date(2021, 1, 31), end=date(2025, 2, 1), noises=(0.0,))


def test_restatement_removes_week53_error(small_bench):
    _rows, summary = small_bench
    s = summary["noise=0.0"]
    assert s["fiscal_restated"]["week53_year"]["mae_pp"] < s["fiscal_unrestated"]["week53_year"]["mae_pp"] / 2
    assert s["fiscal_unrestated"]["all"]["max_pp"] > 15          # P12 of the 53-week year
    assert s["fiscal_year_restated"]["all"]["max_pp"] < 0.5
    assert s["fiscal_year_unrestated"]["all"]["max_pp"] > 1.0


def test_comp_store_rule_reduces_bias(small_bench):
    _rows, summary = small_bench
    s = summary["noise=0.0"]
    assert abs(s["fiscal_restated+all_stores"]["all"]["bias_pp"]) > abs(s["fiscal_restated"]["all"]["bias_pp"])


def test_truth_is_recovered_on_clean_windows(small_bench):
    rows, _ = small_bench
    # With zero noise, restated windows that no moving holiday touches are within
    # 0.5 pp of the truth (what remains is seasonality drifting one day per year).
    clean = [r for r in rows if r["arm"] == "fiscal_restated" and not r["tags"]]
    assert clean and max(abs(r["error_pp"]) for r in clean) < 0.5
    # Calendar months are off even without holiday moves (weekday mix, leap day).
    cal = [r for r in rows if r["arm"] == "calendar_month" and not r["tags"]]
    assert max(abs(r["error_pp"]) for r in cal) > 2


def test_tags():
    cfg = CalendarConfig()
    r = {"method": "fiscal_restated", "year": 2024, "cur_start": "2024-03-03", "cur_end": "2024-04-06",
         "prev_start": "2023-03-05", "prev_end": "2023-04-08"}
    assert experiment.tags_for(cfg, r) == ["easter_shift", "week53_year"]


def test_cli_end_to_end(tmp_path, capsys):
    assert main(["years", "2023", "2024"]) == 0
    assert "2023,2023-01-29,2024-02-03,53" in capsys.readouterr().out
    assert main(["check", str(ROOT / "samples" / "nrf_published_years.csv")]) == 0
    bad = tmp_path / "bad.csv"
    bad.write_text("fiscal_year,start,end\n2023,2023-01-29,2024-01-27\n")
    assert main(["check", str(bad)]) == 1
    assert main(["build-dim", "--start", "2024-01-01", "--end", "2024-03-01",
                 "--out", str(tmp_path / "d.csv")]) == 0
    db = str(tmp_path / "w.sqlite")
    data = tmp_path / "data"
    assert main(["synth", "--out-dir", str(data), "--start", "2022-01-30", "--end", "2024-02-03",
                 "--stores", "3"]) == 0
    assert main(["load", "--db", db, "--stores", str(data / "stores.csv"),
                 "--sales", str(data / "bad_missing.csv")]) == 2
    assert main(["load", "--db", db, "--stores", str(data / "stores.csv"),
                 "--sales", str(ROOT / "samples" / "bad_sales.csv")]) == 1
    assert main(["load", "--db", db, "--stores", str(data / "stores.csv"),
                 "--sales", str(data / "sales.csv")]) == 0
    capsys.readouterr()
    assert main(["comps", "--db", db, "--method", "fiscal_year_unrestated"]) == 0
    out = capsys.readouterr().out
    assert "FY2023" in out and ",371,364," in out
    assert main(["lookup", "2024-02-03"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["fiscal_week"] == 53
