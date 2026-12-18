import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def run(*args):
    return subprocess.run([sys.executable, "-m", "rentfair", *args], cwd=ROOT, capture_output=True, text=True)


@pytest.mark.parametrize("name", ["flat3", "house4", "lopsided5"])
def test_cli_matches_expected(name):
    r = run("solve", f"samples/{name}.json")
    assert r.returncode == 0, r.stderr
    assert r.stdout == (ROOT / "samples" / f"{name}.expected.txt").read_text()


def test_cli_rejects_bad_sum():
    r = run("solve", "samples/bad_sum.json")
    assert r.returncode == 2
    assert "must equal the rent" in r.stderr
