import json
import os
from dataclasses import asdict

from conftest import EXPECTED
from pvwatch import detect, evaluate, pipeline


def truth(rows):
    out = {}
    for sid, date, cause, loss in rows:
        out.setdefault(sid, []).append((date, cause, loss))
    return out


def d(i):
    return f"2025-06-{i:02d}"


def test_truth_events_material_threshold_and_recovery_tail():
    t = truth([("A", d(i), "string_failure" if 3 <= i <= 6 else "", 0.2 if 3 <= i <= 6 else 0.0) for i in range(1, 21)]
              + [("B", d(i), "soiling" if 2 <= i <= 4 else "", 0.03 if 2 <= i <= 4 else 0.0) for i in range(1, 21)])
    events, healthy, ignore = evaluate.truth_events(t, d(1))
    assert len(events) == 1 and events[0]["site_id"] == "A" and events[0]["first_material"] == d(3)
    assert ("A", d(8)) not in healthy and ("A", d(14)) in healthy  # 7-day recovery tail excluded
    assert ("B", d(3)) in ignore and ("B", d(3)) not in healthy  # immaterial event ignored


def test_score_episodes_recall_delay_and_false_alarms():
    t = truth([("A", d(i), "outage" if 5 <= i <= 6 else "", 1.0 if 5 <= i <= 6 else 0.0) for i in range(1, 30)]
              + [("B", d(i), "", 0.0) for i in range(1, 30)])
    events, healthy, _ = evaluate.truth_events(t, d(1))
    hit = detect.Episode("A", d(5), d(6), d(6), 0.0, [d(6)], cause="outage")
    false = detect.Episode("B", d(10), d(11), d(12), 0.8, [d(11), d(12)])
    m = evaluate.score_episodes([hit, false], events, healthy)
    assert m["recall"] == 1.0 and m["mean_delay_days"] == 1
    assert m["false_episodes"] == 1 and m["cause_accuracy"] == 1.0
    assert m["false_alert_days_per_100"] == round(100 * 2 / len(healthy), 3)


def test_default_params_match_benchmark_tuning():
    with open(os.path.join(EXPECTED, "bench.json")) as f:
        tuned = json.load(f)["tuned_params"]
    assert {m: asdict(p) for m, p in pipeline.DEFAULT_PARAMS.items()} == tuned


def test_benchmark_smoke(tmp_path):
    res = evaluate.benchmark(str(tmp_path), val_seed=1, test_seeds=(2,), n_sites=8)
    assert set(res["test_pooled"]) == {"zero_only", "prior", "peer", "ml"}
    assert res["test_pooled"]["zero_only"]["false_episodes"] == 0
    md = evaluate.to_markdown(res)
    assert "matched false-episode budget" in md
