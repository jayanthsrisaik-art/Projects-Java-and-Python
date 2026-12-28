import csv
import json
import sqlite3
from pathlib import Path

from punchclock.cli import main
from punchclock.model import Policy
from punchclock.pipeline import run

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "punches.csv"
EXPECTED = ROOT / "samples" / "expected"


def test_sample_matches_expected_outputs(tmp_path):
    summary = run(SAMPLE, tmp_path / "p.db", tmp_path / "out", Policy())
    for name in ("shifts", "exceptions", "timesheet_daily", "timesheet_weekly", "rejects"):
        assert (tmp_path / "out" / f"{name}.csv").read_text() == (EXPECTED / f"{name}.csv").read_text(), name
    assert summary == json.loads((EXPECTED / "run_summary.json").read_text())


def test_sample_key_facts(tmp_path):
    run(SAMPLE, tmp_path / "p.db", tmp_path / "out", Policy())
    weeks = {r["employee_id"]: r for r in csv.DictReader((tmp_path / "out" / "timesheet_weekly.csv").open())}
    assert weeks["E01"]["worked_hours"] == "48.50" and weeks["E01"]["overtime_hours"] == "8.50"
    assert weeks["E02"]["needs_review"] == "1" and weeks["E05"]["needs_review"] == "1"
    assert weeks["E04"]["doubletime_hours"] == "1.25" and weeks["E04"]["needs_review"] == "0"


def test_rerun_is_idempotent(tmp_path):
    db = tmp_path / "p.db"
    run(SAMPLE, db, None, Policy())
    first = sqlite3.connect(db).execute("SELECT * FROM timesheet_weekly ORDER BY 1, 2").fetchall()
    second_summary = run(SAMPLE, db, None, Policy())
    conn = sqlite3.connect(db)
    assert second_summary["load"]["inserted"] == 0
    assert conn.execute("SELECT * FROM timesheet_weekly ORDER BY 1, 2").fetchall() == first
    assert conn.execute("SELECT COUNT(*) FROM punches").fetchone()[0] == 40


def test_cli_fail_on_review_exit_code(tmp_path, capsys):
    args = ["run", str(SAMPLE), "--db", str(tmp_path / "p.db"), "--out", str(tmp_path / "o")]
    assert main(args) == 0
    assert main(args + ["--fail-on-review"]) == 2
    assert json.loads(capsys.readouterr().out.split("\n}\n")[0] + "\n}")["weeks_needing_review"] == 2
