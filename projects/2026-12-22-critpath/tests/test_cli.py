import json
from pathlib import Path

import pytest

from critpath.cli import main

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = str(ROOT / "samples" / "checkout_spans.jsonl")
BROKEN = str(ROOT / "samples" / "broken_spans.jsonl")
EXPECTED = ROOT / "samples" / "expected"


@pytest.mark.parametrize("args,golden", [
    (["analyze", SAMPLE], "analyze_batch.txt"),
    (["analyze", SAMPLE, "--skew", "none"], "analyze_none.txt"),
    (["skew", SAMPLE], "skew.txt"),
    (["trace", SAMPLE, "t007-00003"], "trace_t007-00003_batch.txt"),
    (["trace", SAMPLE, "t007-00003", "--skew", "none"], "trace_t007-00003_none.txt"),
    (["analyze", BROKEN], "analyze_broken.txt"),
])
def test_golden_outputs(args, golden, capsys):
    assert main(args) == 0
    assert capsys.readouterr().out == (EXPECTED / golden).read_text()


def test_strict_and_json(capsys):
    assert main(["analyze", BROKEN, "--strict"]) == 1
    capsys.readouterr()
    assert main(["analyze", SAMPLE, "--json"]) == 0
    rep = json.loads(capsys.readouterr().out)
    assert rep["traces"] == 40 and rep["ops"][0]["op"] == "tax:calc"
    assert abs(sum(o["cp_share"] for o in rep["ops"]) - 1) < 1e-9


def test_missing_trace_and_bad_quantile(capsys):
    assert main(["trace", SAMPLE, "nope"]) == 2
    with pytest.raises(SystemExit):
        main(["analyze", SAMPLE, "--slow-quantile", "0"])


def test_synth_matches_committed_sample(tmp_path, capsys):
    out, truth = tmp_path / "s.jsonl", tmp_path / "t.json"
    assert main(["synth", str(out), "--traces", "40", "--seed", "7", "--skew-ms", "10", "--partial",
                 "--truth", str(truth)]) == 0
    assert out.read_text() == Path(SAMPLE).read_text()
    assert truth.read_text() == (ROOT / "samples" / "checkout_truth.json").read_text()
