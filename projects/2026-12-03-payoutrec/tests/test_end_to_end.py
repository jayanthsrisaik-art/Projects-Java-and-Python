import json
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from payoutrec.baseline import reconcile_baseline
from payoutrec.evaluate import evaluate, score
from payoutrec.generate import generate, write_dataset
from payoutrec.load import load
from payoutrec.match import reconcile
from payoutrec.report import save, summary

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"


def _run(data, tmp_path):
    d = tmp_path / "d"
    write_dataset(data, d)
    conn = sqlite3.connect(":memory:")
    counts = load(d, conn)
    return conn, counts


def test_generator_is_deterministic():
    a, b = generate(seed=11), generate(seed=11)
    assert a["truth"] == b["truth"] and a["bank"] == b["bank"]
    assert generate(seed=12)["truth"] != a["truth"]


@pytest.mark.parametrize("seed", [21, 22, 23])
def test_standard_profile_recovers_truth(tmp_path, seed):
    data = generate(seed=seed)
    conn, counts = _run(data, tmp_path)
    assert counts["rejects"] == 0
    res = reconcile(conn, data["config"])
    s = score(res, data["truth"])
    assert s["exceptions"]["fp"] == 0 and s["exceptions"]["fn"] == 0
    assert s["deposit_links"]["recall"] == 1.0 and s["deposit_links"]["precision"] == 1.0
    assert s["order_links"]["recall"] == 1.0
    save(conn, res)
    assert all(summary(conn, res, counts)["waterfall_cents"]["checks"].values())
    in_transit = {p for p, st in res.payout_status.items() if st == "in_transit"}
    assert in_transit == set(data["truth"]["in_transit"])


def test_stress_misses_only_credits_posted_after_window(tmp_path):
    data = generate(seed=3, profile="stress")
    late = set(data["truth"]["posted_after_window"])
    assert late, "seed chosen to contain a very late credit"
    conn, _ = _run(data, tmp_path)
    res = reconcile(conn, data["config"])
    links = {(p, l) for p, l, _ in res.deposit_links}
    true_links = set(data["truth"]["payout_deposit"].items())
    assert links <= true_links  # never a wrong link
    assert {p for p, _ in true_links - links} <= late


def test_beats_baseline_on_stress():
    ev = evaluate([201, 202], profile="stress")["aggregate"]
    ours, base = ev["payoutrec"], ev["baseline"]
    assert ours["exceptions"]["precision"] > base["exceptions"]["precision"] + 0.5
    assert ours["deposit_links"]["recall"] > base["deposit_links"]["recall"]
    assert ours["order_links"]["recall"] > base["order_links"]["recall"]


def test_baseline_makes_the_documented_mistakes(tmp_path):
    data = generate(seed=21)
    conn, _ = _run(data, tmp_path)
    s = score(reconcile_baseline(conn, data["config"]), data["truth"])
    assert s["exceptions_by_type"]["duplicate_charge"]["recall"] == 0.0
    assert s["exceptions_by_type"]["order_without_charge"]["fp"] > 100


def test_rerun_into_same_db_is_idempotent(tmp_path):
    out1, out2, db = tmp_path / "o1", tmp_path / "o2", tmp_path / "rec.db"
    for out in (out1, out2):
        r = subprocess.run([sys.executable, "-m", "payoutrec", "run", "--data", str(SAMPLES / "input"),
                            "--db", str(db), "--out", str(out)], cwd=ROOT, capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
    for f in ("summary.json", "exceptions.csv", "deposit_links.csv"):
        assert (out1 / f).read_text() == (out2 / f).read_text()
    conn = sqlite3.connect(db)
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 147
    assert conn.execute("SELECT COUNT(*) FROM deposit_links").fetchone()[0] == 27


def test_cli_matches_committed_expected_outputs(tmp_path):
    r = subprocess.run([sys.executable, "-m", "payoutrec", "run", "--data", str(SAMPLES / "input"),
                        "--out", str(tmp_path)], cwd=ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    for f in ("summary.json", "exceptions.csv", "deposit_links.csv"):
        assert (tmp_path / f).read_text() == (SAMPLES / "expected" / f).read_text(), f
    truth = json.loads((SAMPLES / "input" / "truth.json").read_text())
    got = {tuple(line.split(",")[:2]) for line in
           (tmp_path / "exceptions.csv").read_text().splitlines()[1:]}
    assert got == {tuple(e) for e in truth["exceptions"]}


def test_cli_fail_on_exceptions_exit_code(tmp_path):
    r = subprocess.run([sys.executable, "-m", "payoutrec", "run", "--data", str(SAMPLES / "input"),
                        "--out", str(tmp_path), "--fail-on-exceptions"], cwd=ROOT,
                       capture_output=True, text=True)
    assert r.returncode == 2
