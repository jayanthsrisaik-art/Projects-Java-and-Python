import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(*args):
    return subprocess.run([sys.executable, "-m", "chorewheel", *args], cwd=ROOT, check=True,
                          capture_output=True, text=True).stdout


def test_balanced_plan_matches_expected():
    out = run("plan", "samples/house.json", "--today", "2026-12-25", "--days", "7")
    assert out == (ROOT / "samples/plan_2026-12-25.expected.txt").read_text()


def test_round_robin_plan_matches_expected():
    out = run("plan", "samples/house.json", "--today", "2026-12-25", "--days", "7", "--planner", "round_robin")
    assert out == (ROOT / "samples/plan_2026-12-25_round_robin.expected.txt").read_text()


def test_seed_then_api_matches_cli_plan(tmp_path):
    from datetime import date

    from fastapi.testclient import TestClient

    from chorewheel.api import create_app

    db = tmp_path / "h.db"
    run("seed", "samples/house.json", "--db", str(db))
    c = TestClient(create_app(str(db), clock=lambda: date(2026, 12, 25), horizon=7, stickiness=0))
    s = c.get("/api/state").json()
    names = {m["id"]: m["name"] for m in s["members"]}
    expected = (ROOT / "samples/plan_2026-12-25.expected.txt").read_text().splitlines()[1:21]
    got = [f"{p['day']}  {p['chore']:<20} {p['minutes']:>4}  {names[p['assignee']]}"
           + (" (pinned)" if p["pinned"] else "") for p in s["plan"]]
    assert got == expected
