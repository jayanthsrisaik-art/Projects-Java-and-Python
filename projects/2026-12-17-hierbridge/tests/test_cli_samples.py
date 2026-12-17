"""End-to-end: the CLI on the sample files reproduces the committed expected outputs."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"


def run(*args):
    return subprocess.run([sys.executable, "-m", "hierbridge", *args], cwd=ROOT,
                          capture_output=True, text=True)


def test_sample_outputs_match_expected(tmp_path):
    db = str(tmp_path / "wh.db")
    b = run("build", str(SAMPLES / "changes.csv"), str(SAMPLES / "postings.csv"), "--db", db)
    assert b.returncode == 0, b.stderr
    assert json.loads(b.stdout) == json.loads((SAMPLES / "expected_build_summary.json").read_text())
    r = run("rollup", "--db", db, "--mode", "as-was", "--from", "2026-01-01", "--to", "2026-06-30")
    assert r.returncode == 0 and "reconciled=True" in r.stderr
    assert r.stdout == (SAMPLES / "expected_rollup_as_was.csv").read_text()
    r = run("rollup", "--db", db, "--mode", "as-is", "--from", "2026-01-01", "--to", "2026-06-30",
            "--report-date", "2026-12-31")
    assert r.stdout == (SAMPLES / "expected_rollup_as_is.csv").read_text()
    assert run("rejects", "--db", db).stdout == (SAMPLES / "expected_rejects.csv").read_text()
    assert run("check", "--db", db).stdout.strip() == "OK"
    p = run("path", "--db", db, "--node", "EMEA", "--date", "2026-04-01")
    assert p.stdout.strip() == "Acme Co (CO) > Sales (SALES) > Global Sales (GLOBAL) > Sales EMEA (EMEA)"
    assert run("path", "--db", db, "--node", "QA", "--date", "2026-07-01").returncode == 1


def test_max_level_filter_and_bad_input(tmp_path):
    db = str(tmp_path / "wh.db")
    run("build", str(SAMPLES / "changes.csv"), str(SAMPLES / "postings.csv"), "--db", db)
    r = run("rollup", "--db", db, "--from", "2026-01-01", "--to", "2026-12-31", "--max-level", "1")
    levels = {line.split(",")[3] for line in r.stdout.splitlines()[1:]}
    assert levels <= {"0", "1"}
    bad = tmp_path / "bad.csv"
    bad.write_text("node_id\nA\n")
    b = run("build", str(bad), str(SAMPLES / "postings.csv"), "--db", db)
    assert b.returncode == 2 and "missing columns" in b.stderr
