import json
from pathlib import Path

import numpy as np
import pytest

from deferroute import HUMAN
from deferroute.cli import main
from deferroute.data import GenConfig, chronological_thread_split, generate, read_jsonl
from deferroute.experiment import fit_router, format_report, run
from deferroute.model import Router

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def default_router():
    rows = generate(GenConfig())
    tr, ca, _ = chronological_thread_split(rows)
    router, _choices = fit_router(tr, ca, 0.05, 0.1)
    return router


def test_sample_routes_match_expected(default_router):
    got = default_router.route(read_jsonl(ROOT / "samples/tickets.jsonl"))
    expected = read_jsonl_any(ROOT / "samples/expected_routes.jsonl")
    assert len(got) == len(expected)
    for g, e in zip(got, expected):
        assert (g["id"], g["decision"], g["queue"], g["suggested_queue"]) == (e["id"], e["decision"], e["queue"], e["suggested_queue"])
        assert g["confidence"] == pytest.approx(e["confidence"], abs=2e-3)


def read_jsonl_any(path):
    return [json.loads(l) for l in Path(path).read_text().splitlines() if l.strip()]


def test_vague_tickets_go_to_humans(default_router):
    out = default_router.route([{"id": "v", "text": "please call me back about my issue"}])
    assert out[0]["decision"] == HUMAN and out[0]["queue"] is None


def test_save_load_roundtrip(tmp_path, default_router):
    p = tmp_path / "r.pkl"
    default_router.save(p)
    loaded = Router.load(p)
    assert loaded.tau == default_router.tau
    rows = [{"id": 1, "text": "i was charged twice"}]
    assert loaded.route(rows) == default_router.route(rows)


def test_small_run_report_structure_and_invariants():
    router, rep = run(GenConfig(n_threads=1500, seed=5), alpha=0.08, delta=0.1, n_resamples=20, fresh_threads=3000)
    fc = rep["full_coverage"]
    assert fc["model"]["accuracy"] > fc["majority_class"]["accuracy"] + 0.4
    sel = {s["method"]: s for s in rep["selective"]}
    assert set(sel) == {"keyword_rules", "model+naive_threshold", "model+ltt_threshold"}
    ltt, naive = sel["model+ltt_threshold"], sel["model+naive_threshold"]
    if ltt["tau"] is not None and naive["tau"] is not None:
        assert ltt["tau"] >= naive["tau"]  # the guaranteed threshold is never looser
        assert ltt["cal_risk_upper_bound"] <= 0.08 + 1e-12
    g = rep["guarantee_check"]
    assert 0 <= g["ltt"]["violation_rate"] <= 1
    la = rep["leakage_ablation"]
    assert la["random_split_test_tickets_whose_thread_is_in_train"] > 0.2
    text = format_report(rep)
    assert "Leakage ablation" in text and "model+ltt_threshold" in text


def test_cli_generate_train_route(tmp_path, capsys):
    data = tmp_path / "t.jsonl"
    assert main(["generate", "--out", str(data), "--threads", "800", "--seed", "2"]) == 0
    model = tmp_path / "m.pkl"
    assert main(["train", "--data", str(data), "--model", str(model), "--alpha", "0.1"]) == 0
    out = tmp_path / "o.jsonl"
    assert main(["route", "--model", str(model), "--input", str(ROOT / "samples/tickets.jsonl"), "--out", str(out)]) == 0
    routes = read_jsonl_any(out)
    assert len(routes) == 10
    assert all(r["decision"] in ("auto", HUMAN) for r in routes)
    assert all((r["queue"] is None) == (r["decision"] == HUMAN) for r in routes)
    assert main(["evaluate", "--data", str(data)]) == 2
