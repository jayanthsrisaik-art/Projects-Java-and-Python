import json
from pathlib import Path

from retrystorm.cli import main
from retrystorm.report import sparkline

ROOT = Path(__file__).resolve().parents[1]


def test_compare_writes_reports(tmp_path, capsys):
    rc = main(["compare", "--scenarios", str(ROOT / "samples/smoke/brownout_small.json"),
               "--policies", str(ROOT / "samples/policies.json"), "--seeds", "1", "2", "--out", str(tmp_path)])
    assert rc == 0
    data = json.loads((tmp_path / "report.json").read_text())
    rows = data["scenarios"]["brownout_small"]["policies"]
    assert set(rows) == {p["name"] for p in json.loads((ROOT / "samples/policies.json").read_text())["policies"]}
    assert rows["naive"]["recovered"] == "0/2"
    md = (tmp_path / "report.md").read_text()
    assert "| naive |" in md and "## brownout_small" in md


def test_unknown_policy_is_a_usage_error(capsys):
    rc = main(["run", "--scenario", str(ROOT / "samples/smoke/brownout_small.json"),
               "--policies", str(ROOT / "samples/policies.json"), "--policy", "nope"])
    assert rc == 2
    assert "unknown policy" in capsys.readouterr().err


def test_missing_file_is_reported_not_raised(capsys):
    assert main(["run", "--scenario", "does/not/exist.json", "--policy", "naive",
                 "--policies", str(ROOT / "samples/policies.json")]) == 2
    assert "error:" in capsys.readouterr().err


def test_sparkline():
    assert sparkline([1.0] * 5 + [0.0] * 5 + [None] * 5, bucket=5) == "█ ·"


def test_sweep_finds_the_tipping_point(tmp_path):
    rc = main(["sweep", "--scenario", str(ROOT / "samples/smoke/brownout_small.json"),
               "--policies", str(ROOT / "samples/policies.json"), "--only", "naive", "jitter+budget",
               "--lengths", "0.5", "4", "--seeds", "1", "2", "--out", str(tmp_path)])
    assert rc == 0
    sw = json.loads((tmp_path / "sweep.json").read_text())
    assert set(sw["policies"]) == {"naive", "jitter+budget"}
    assert sw["policies"]["naive"]["0.5"]["recovered"] == "2/2"
    assert sw["policies"]["naive"]["4"]["recovered"] == "0/2"
    assert sw["policies"]["jitter+budget"]["4"]["recovered"] == "2/2"
    assert "| naive |" in (tmp_path / "sweep.md").read_text()


def test_sweep_rejects_unknown_policy(capsys):
    assert main(["sweep", "--scenario", str(ROOT / "samples/smoke/brownout_small.json"),
                 "--policies", str(ROOT / "samples/policies.json"), "--only", "zzz"]) == 2
