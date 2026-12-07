import json
from pathlib import Path

import pytest

from skewjoin import bench
from skewjoin.cli import main
from skewjoin.table import read_csv

ROOT = Path(__file__).resolve().parents[1]
S = ROOT / "samples"
JOIN = ["--left", str(S / "orders.csv"), "--left-key", "customer_id",
        "--right", str(S / "customers.csv"), "--right-key", "customer_id"]


def test_plan_matches_expected_sample(tmp_path):
    out = tmp_path / "plan.json"
    assert main(["plan", *JOIN, "--join", "left", "--partitions", "4", "--sample-rate", "1.0",
                 "--out", str(out)]) == 0
    assert json.loads(out.read_text()) == json.loads((S / "expected" / "plan.json").read_text())


def test_explain_matches_expected(capsys):
    assert main(["explain", str(S / "expected" / "plan.json")]) == 0
    assert capsys.readouterr().out == (S / "expected" / "explain.txt").read_text()


def test_run_with_plan_reproduces_expected_rows_and_summary(tmp_path, capsys):
    out = tmp_path / "joined.csv"
    rc = main(["run", *JOIN, "--plan", str(S / "expected" / "plan.json"), "--verify", "--out", str(out)])
    assert rc == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary == json.loads((S / "expected" / "run_plan.json").read_text())
    assert summary["verified_against_sqlite"] is True
    assert out.read_text() == (S / "expected" / "joined.csv").read_text()


def test_hash_run_is_more_skewed_than_plan(capsys):
    assert main(["run", *JOIN, "--join", "left", "--partitions", "4", "--verify"]) == 0
    hashed = json.loads(capsys.readouterr().out)
    assert hashed == json.loads((S / "expected" / "run_hash.json").read_text())
    planned = json.loads((S / "expected" / "run_plan.json").read_text())
    assert planned["max_partition_work"] < hashed["max_partition_work"]


def test_run_rejects_join_type_mismatch(capsys):
    assert main(["run", *JOIN, "--plan", str(S / "expected" / "plan.json"), "--join", "inner"]) == 2


def test_bad_key_column_is_reported(capsys):
    args = ["plan", "--left", str(S / "orders.csv"), "--left-key", "nope",
            "--right", str(S / "customers.csv"), "--right-key", "customer_id"]
    assert main(args) == 2
    assert "no column 'nope'" in capsys.readouterr().err


def test_gen_writes_csvs(tmp_path, capsys):
    assert main(["gen", "uniform", "--out", str(tmp_path)]) == 0
    info = json.loads(capsys.readouterr().out)
    assert len(read_csv(info["left"])) == 40_000 and info["join"] == "inner"


def test_read_csv_rejects_ragged_rows(tmp_path):
    p = tmp_path / "bad.csv"
    p.write_text("a,b\n1,2\n3\n")
    with pytest.raises(ValueError, match="bad.csv:3"):
        read_csv(p)


def test_bench_small_run_is_correct(tmp_path):
    report = bench.run(seeds=(0,), scenarios=["uniform", "factfact"], out_dir=tmp_path, log=lambda *_: None)
    assert all(s["all_correct"] for s in report["summary"])
    by = {(s["scenario"], s["strategy"]): s for s in report["summary"]}
    assert by[("factfact", "skewjoin 10% sample")]["imbalance"] < by[("factfact", "hash")]["imbalance"] / 3
    assert (tmp_path / "benchmark.md").exists()
