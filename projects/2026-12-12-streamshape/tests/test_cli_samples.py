"""Every sample output, checked through the CLI, matches its expected result."""
import io
import json
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from streamshape.cli import main

ROOT = Path(__file__).resolve().parent.parent
OUTPUTS = sorted((ROOT / "samples" / "outputs").iterdir())


def schema_for(path: Path) -> Path:
    for name in ("create_ticket", "book_meeting", "record_invoice"):
        if path.stem.startswith(name):
            return ROOT / "samples" / "schemas" / f"{name}.json"
    raise AssertionError(path)


def run(*args):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = main([str(a) for a in args])
    return code, buf.getvalue()


@pytest.mark.parametrize("out", OUTPUTS, ids=lambda p: p.stem)
def test_check_matches_expected(out):
    code, text = run("check", schema_for(out), out)
    expected = json.loads((ROOT / "samples" / "expected" / f"{out.stem}.json").read_text())
    assert json.loads(text) == expected
    assert code == (0 if expected["status"] == "valid" else 1)


def test_expected_statuses_cover_every_outcome():
    statuses = {json.loads(p.read_text())["status"] for p in (ROOT / "samples" / "expected").iterdir()}
    assert statuses == {"valid", "invalid", "syntax_error", "truncated"}


def test_watch_and_demo_run():
    code, text = run("watch", ROOT / "samples/schemas/record_invoice.json", ROOT / "samples/outputs/record_invoice_valid.json")
    assert code == 0 and "$.total = 121.0" in text and "status: valid" in text
    code, text = run("demo")
    assert code == 0 and "attempt 2: valid" in text
