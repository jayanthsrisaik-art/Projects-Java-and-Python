import json
from pathlib import Path

import pytest

from runoff.cli import main
from runoff.cvr import parse_cvr

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


def test_parse_marks():
    ids, ballots = parse_cvr("ballot_id,rank1,rank2,rank3\nx,A| B,,C\ny,,,\n")
    assert ids == ["x", "y"]
    assert ballots[0] == [("A", "B"), (), ("C",)]
    assert ballots[1] == [(), (), ()]


@pytest.mark.parametrize("text", [
    "",
    "id,rank1\nx,A\n",
    "ballot_id,rank2\nx,A\n",
    "ballot_id,rank1\nx,A\nx,B\n",
    "ballot_id,rank1\n,A\n",
    "ballot_id,rank1\nx,A,B\n",
])
def test_parse_rejects_bad_files(text):
    with pytest.raises(ValueError):
        parse_cvr(text)


@pytest.mark.parametrize("name,args", [
    ("council", ["--seed", "council-2026"]),
    ("backward_tie", ["--seed", "demo"]),
    ("lot_tie", ["--seed", "demo"]),
])
def test_samples_match_expected_output(name, args, capsys):
    assert main(["tabulate", str(SAMPLES / f"{name}_cvr.csv"), *args]) == 0
    out = capsys.readouterr().out
    assert out == (SAMPLES / f"{name}_expected.txt").read_text()


def test_council_json_matches_expected(capsys):
    main(["tabulate", str(SAMPLES / "council_cvr.csv"), "--seed", "council-2026", "--json"])
    got = json.loads(capsys.readouterr().out)
    assert got == json.loads((SAMPLES / "council_expected.json").read_text())
    assert got["winner"] == "Birch" and got["plurality_winner"] == "Alder"


def test_council_rules_change_outcome_details(capsys):
    # With unlimited skips the double-skip ballot transfers instead of exhausting.
    main(["tabulate", str(SAMPLES / "council_cvr.csv"), "--max-skips", "none", "--json"])
    got = json.loads(capsys.readouterr().out)
    assert got["rounds"][-1]["exhausted"]["skipped"] == 0
    assert got["rounds"][-1]["tallies"]["Birch"] == 26


def test_unknown_candidate_is_an_error(capsys):
    rc = main(["tabulate", str(SAMPLES / "council_cvr.csv"), "--candidates", "Alder,Birch"])
    assert rc == 2
    assert "unknown candidate" in capsys.readouterr().err
