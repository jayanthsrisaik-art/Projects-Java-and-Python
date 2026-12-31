import filecmp
import subprocess
import sys

from conftest import ROOT, SAMPLES

INPUT = SAMPLES / "input"
ARGS = ["--events", str(INPUT / "events.csv"), "--plans", str(INPUT / "plans.csv"),
        "--fx", str(INPUT / "fx.csv")]


def cli(*args):
    return subprocess.run([sys.executable, "-m", "mrrbridge", *args], cwd=ROOT,
                          capture_output=True, text=True)


def test_run_reproduces_expected_sample_outputs(tmp_path):
    p = cli("run", *ARGS, "--start", "2026-01", "--end", "2026-04", "--out", str(tmp_path),
            "--cross-check", "--db", str(tmp_path / "stages.db"))
    assert p.returncode == 0, p.stderr
    assert "engines agree" in p.stdout and "invariants: all hold" in p.stdout
    for name in ("bridge.csv", "customer_movements.csv", "rejects.csv"):
        assert filecmp.cmp(tmp_path / name, SAMPLES / "expected" / name, shallow=False), name
    assert (tmp_path / "stages.db").exists()


def test_restate_reports_the_late_correction():
    p = cli("restate", *ARGS, "--start", "2026-01", "--end", "2026-02",
            "--published-as-of", "2026-03-03T00:00:00")
    assert p.returncode == 0, p.stderr
    assert p.stdout == (SAMPLES / "expected" / "restate_feb.txt").read_text()


def test_reference_engine_via_cli(tmp_path):
    p = cli("run", *ARGS, "--start", "2026-01", "--end", "2026-04", "--out", str(tmp_path),
            "--engine", "reference")
    assert p.returncode == 0
    assert filecmp.cmp(tmp_path / "bridge.csv", SAMPLES / "expected" / "bridge.csv", shallow=False)


def test_missing_fx_is_a_clean_error(tmp_path):
    p = cli("run", "--events", str(INPUT / "events.csv"), "--plans", str(INPUT / "plans.csv"),
            "--start", "2026-01", "--end", "2026-04", "--out", str(tmp_path))
    assert p.returncode == 1 and "missing FX rates" in p.stderr


def test_bad_month_argument(tmp_path):
    p = cli("run", *ARGS, "--start", "2026-13", "--end", "2026-04", "--out", str(tmp_path))
    assert p.returncode == 1 and "YYYY-MM" in p.stderr
