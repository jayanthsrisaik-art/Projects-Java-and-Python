import json
from pathlib import Path

from httpfresh.cli import main

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


def test_explain_reports_freshness(capsys):
    assert main(["explain", "-H", "Cache-Control: max-age=120, stale-if-error=30", "--received-ago", "100"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["storable"] and report["freshness_source"] == "max-age"
    assert round(report["ttl"]) == 20 and report["stale_if_error"] == 30


def test_explain_explains_why_not_storable(capsys):
    main(["explain", "--status", "201"])
    report = json.loads(capsys.readouterr().out)
    assert not report["storable"]
    assert "not heuristically cacheable" in report["not_storable_because"][0]


def test_replay_json_and_failure_exit_code(tmp_path, capsys):
    assert main(["replay", "--json", str(SAMPLES / "scenarios" / "03-vary.json")]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["steps"][0]["cache_status"] == "MISS"
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"steps": [{"request": {"url": "http://a.test/"}}]}))
    assert main(["replay", str(bad)]) == 1
