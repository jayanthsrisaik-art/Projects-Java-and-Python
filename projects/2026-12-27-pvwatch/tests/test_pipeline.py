import json
import os

from conftest import EXPECTED, SAMPLES, load_samples
from pvwatch import pipeline, store


def key(a):
    return (a["site_id"], a["start_date"], a["end_date"], a["cause"])


def test_sample_alerts_match_expected_output(sample_db):
    conn = store.connect(sample_db)
    got = pipeline.alerts(conn, "ml")
    with open(os.path.join(EXPECTED, "sample_alerts.json")) as f:
        want = json.load(f)
    assert [key(a) for a in got] == [key(a) for a in want]


def test_sample_alerts_agree_with_ground_truth(sample_db):
    """Every material injected fault in the sample is alerted with the right cause."""
    conn = store.connect(sample_db)
    got = {(a["site_id"], a["cause"]) for a in pipeline.alerts(conn, "ml")}
    assert got == {("S002", "soiling"), ("S003", "string_failure"), ("S005", "outage"), ("S005", "string_failure")}


def test_sample_ingest_matches_expected_report(tmp_path):
    conn = store.connect(str(tmp_path / "x.db"))
    store.ingest_sites(conn, os.path.join(SAMPLES, "sites.csv"))
    rep = {"weather": store.ingest_weather(conn, os.path.join(SAMPLES, "weather.csv")),
           "telemetry": store.ingest_telemetry(conn, os.path.join(SAMPLES, "telemetry.csv"))}
    with open(os.path.join(EXPECTED, "sample_ingest.json")) as f:
        want = json.load(f)
    assert rep["telemetry"] == want["telemetry"] and rep["weather"] == want["weather"]


def test_score_is_deterministic_and_rescore_uses_stored_train_end(tmp_path, sample_db):
    conn = load_samples(str(tmp_path / "d.db"))
    first = pipeline.score(conn, "2025-05-01")
    a1 = [key(a) for a in pipeline.alerts(conn)]
    second = pipeline.score(conn)  # train_end taken from meta
    assert first == second and a1 == [key(a) for a in pipeline.alerts(conn)]
    assert a1 == [key(a) for a in pipeline.alerts(store.connect(sample_db))]


def test_score_without_train_end_fails_cleanly(tmp_path):
    conn = store.connect(str(tmp_path / "e.db"))
    try:
        pipeline.score(conn)
    except ValueError as e:
        assert "train_end" in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_site_summary_flags_open_alerts(sample_db):
    rows = {r["site_id"]: r for r in pipeline.site_summary(store.connect(sample_db))}
    assert rows["S002"]["open_alerts"] == 1
    assert rows["S001"]["open_alerts"] == 0 and rows["S001"]["last_score"] > 0.9
