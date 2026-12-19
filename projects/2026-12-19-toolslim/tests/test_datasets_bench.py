import json
from pathlib import Path

from eval import bench, make_samples
from eval.datasets import SCHEMAS, TEMPLATES, build

ROOT = Path(__file__).resolve().parent.parent


def test_build_is_deterministic_and_split_schemas_are_separated():
    p1, c1 = build("dev", seeds=[0])
    p2, c2 = build("dev", seeds=[0])
    assert [c.question for c in c1] == [c.question for c in c2]
    assert {c.schema for c in c1} == {"orders", "tickets"}
    _, t = build("test", seeds=[100])
    assert "hosts" in {c.schema for c in t}


def test_dev_and_test_templates_do_not_overlap():
    for kind in TEMPLATES["dev"]:
        assert not set(TEMPLATES["dev"][kind]) & set(TEMPLATES["test"][kind])


def test_gold_answers_match_brute_force():
    payloads, cases = build("test", seeds=[101])
    for case in cases:
        cfg = SCHEMAS[case.schema]
        recs = payloads[case.payload_id]
        for k in cfg["path"]:
            recs = recs[k]
        pr = case.probe
        rs = [r for r in recs if all(r[f] == v for f, v in pr["filter"].items())]
        if pr["kind"] == "lookup":
            assert next(r for r in recs if r[cfg["id"]] == pr["id"])[pr["field"]] == pr["answer"]
        elif pr["kind"] == "count":
            assert len(rs) == pr["answer"]
        elif pr["kind"] == "sum":
            assert abs(sum(r[pr["field"]] for r in rs) - pr["answer"]) < 0.01
        else:
            assert max(rs, key=lambda r: r[pr["field"]])[cfg["id"]] == pr["answer"]


def test_quick_bench_runs_and_reader_ceiling_is_perfect():
    res = bench.run("test", seeds=[102], budgets=(800,), strategies=["full", "head", "toolslim"])
    rows = {r["strategy"]: r for r in res["rows"]}
    assert rows["full"]["accuracy"] == 1.0  # the reader answers everything from the full payload
    assert rows["head"]["over_budget"] == 0 and rows["toolslim"]["over_budget"] == 0
    assert rows["toolslim"]["valid_json"] == 1.0
    md = bench.to_markdown([res])
    assert "budget 800" in md


def test_samples_match_regenerated_output():
    for rel, content in make_samples.build().items():
        assert (ROOT / "samples" / rel).read_text(encoding="utf-8") == content, rel


def test_live_grader_parses_replies():
    from toolslim.live import grade_text

    assert grade_text("The total is 1,234.50.", 1234.5) == "correct"
    assert grade_text("UNKNOWN", 3) == "abstain"
    assert grade_text("ORD-12", "ORD-13") == "wrong"


def test_cli_compact_roundtrip(capsys):
    from toolslim.cli import main

    main(["compact", str(ROOT / "samples/orders_payload.json"), "-q", "refunded orders", "-b", "400"])
    out = capsys.readouterr().out
    assert json.loads(out)["data"]["orders"]["_toolslim"]["total"] == 120


def test_wrap_decorator():
    from toolslim.wrap import slim_tool

    @slim_tool(budget=300)
    def list_orders():
        return json.loads((ROOT / "samples/orders_payload.json").read_text())

    out = list_orders(_question="refunded orders")
    assert json.loads(out)["data"]["orders"]["match"]["filter"] == {"status": ["refunded"]}
