"""The numbers in README.md and results/metrics.json must come from this code, unchanged."""
import json

from perunit import store


def _strip(res):
    return {k: v for k, v in res.items() if k != "_model"}


def test_metrics_file_matches_a_fresh_run(evaluation, root):
    saved = json.loads((root / "results/metrics.json").read_text())
    assert saved == json.loads(json.dumps(_strip(evaluation)))


def test_headline_claims(evaluation):
    by = {r["method"]: r for r in evaluation["challenge_test"]}
    assert by["model_full"]["accuracy"] > by["baseline_rules"]["accuracy"]
    assert by["model_full"]["silent_error_rate"] < by["baseline_rules"]["silent_error_rate"]
    for row in evaluation["challenge_test_rows"]:
        if not row["model_ok"]:
            assert row["review"], row  # every test-set error was routed to review


def test_sample_outputs_reproduce(model, root, tmp_path):
    expected_parse = [json.loads(l) for l in (root / "samples/expected/parse_titles.jsonl").read_text().splitlines()]
    titles = (root / "samples/titles.txt").read_text().splitlines()
    for title, exp in zip(titles, expected_parse):
        p = model.parse(title)
        got = p.as_dict()
        got["needs_review"] = p.quantity is None or p.confidence < model.threshold
        assert got == exp
    con = store.connect(tmp_path / "s.db")
    rep = store.ingest_csv(con, root / "samples/listings.csv", model).as_dict()
    first = json.loads((root / "samples/expected/ingest_report.jsonl").read_text())
    assert {"file": first["file"]} | rep == first
    for group in ("coffee", "soda"):
        assert store.compare(con, group) == json.loads((root / f"samples/expected/compare_{group}.json").read_text())
    review = [json.loads(l) for l in (root / "samples/expected/review_queue.jsonl").read_text().splitlines()]
    assert store.review_queue(con, 50) == review
