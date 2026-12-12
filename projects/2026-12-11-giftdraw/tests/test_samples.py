import contextlib
import io
from pathlib import Path

import pytest

from giftdraw.cli import main

SAMPLES = Path(__file__).resolve().parent.parent / "samples"

CASES = [
    (["check", "family.json"], "check_family.expected.txt", 0),
    (["check", "family.json", "--mode", "any"], "check_family_mode_any.expected.txt", 0),
    (["draw", "family.json", "--seed", "7"], "draw_family_seed_7.expected.txt", 0),
    (["check", "impossible.json"], "check_impossible.expected.txt", 1),
    (["check", "impossible.json", "--json"], "check_impossible_json.expected.json", 1),
]


@pytest.mark.parametrize("args,expected,code", CASES)
def test_cli_matches_expected_output(args, expected, code):
    args = [args[0], str(SAMPLES / args[1]), *args[2:]]
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert main(args) == code
    assert buf.getvalue() == (SAMPLES / expected).read_text()
