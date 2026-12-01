import json
from pathlib import Path

import pytest

from httpfresh.replay import ScenarioError, format_results, replay_file, run_scenario

SAMPLES = Path(__file__).resolve().parents[1] / "samples"
SCENARIOS = sorted((SAMPLES / "scenarios").glob("*.json"))


def test_there_are_scenarios():
    assert len(SCENARIOS) >= 8


@pytest.mark.parametrize("path", SCENARIOS, ids=lambda p: p.stem)
def test_scenario_matches_expected_output(path):
    name, results = replay_file(path)
    expected = (SAMPLES / "expected" / f"{path.stem}.txt").read_text()
    assert format_results(name, results) == expected


def _statuses(path):
    return [r.cache_status for r in replay_file(SAMPLES / "scenarios" / path)[1]]


def test_key_behaviours_spelled_out():
    # independent of the golden files: the headline decision per scenario
    assert _statuses("01-max-age-etag.json") == ["MISS", "HIT", "REVALIDATED", "HIT", "REFRESHED", "HIT"]
    assert "STALE_WHILE_REVALIDATE" in _statuses("04-stale-extensions.json")
    assert _statuses("05-revalidation-rules.json")[4] == "GATEWAY_TIMEOUT"
    assert _statuses("06-invalidation.json")[-1] == "HIT"  # failed DELETE did not invalidate
    _, results = replay_file(SAMPLES / "scenarios" / "06-invalidation.json")
    post = next(r for r in results if r.method == "POST")
    assert post.invalidated == ["http://api.test/orders"]  # evil.test Content-Location ignored


def test_unscripted_origin_call_is_an_error():
    scenario = {"steps": [{"request": {"url": "http://a.test/"}}]}
    with pytest.raises(ScenarioError, match="no origin response was scripted"):
        run_scenario(scenario)


def test_unused_origin_response_is_an_error():
    ok = {"status": 200, "headers": {"Cache-Control": "max-age=60"}}
    scenario = {"steps": [{"request": {"url": "http://a.test/"}, "origin": ok},
                          {"request": {"url": "http://a.test/"}, "origin": ok}]}
    with pytest.raises(ScenarioError, match="not used"):
        run_scenario(scenario)


def test_scenarios_are_valid_json_with_names():
    for path in SCENARIOS:
        data = json.loads(path.read_text())
        assert data["name"] and data["steps"]
