"""End-to-end: the committed sample runs and expected reports are what the CLI produces."""

import json

import pytest

from evalpair.cli import main

from conftest import ROOT

S = ROOT / "samples"


@pytest.mark.parametrize("variant", ["prompt_a", "prompt_b", "cheap_model"])
def test_run_reproduces_committed_sample_runs(tmp_path, variant):
    out = tmp_path / f"{variant}.jsonl"
    rc = main(["run", "--cases", str(S / "cases.jsonl"), "--variant", str(S / "variants" / f"{variant}.json"),
               "--samples", "5", "--backend", "mock", "--out", str(out)])
    assert rc == 0
    assert out.read_text() == (S / "runs" / f"{variant}.jsonl").read_text()


@pytest.mark.parametrize("name,b,extra,code", [
    ("prompt_b_vs_a", "prompt_b", [], 0),
    ("cheap_vs_a_margin5", "cheap_model", ["--margin", "0.05", "--gate"], 1),
])
def test_compare_reproduces_expected_reports(tmp_path, capsys, name, b, extra, code):
    js = tmp_path / "r.json"
    rc = main(["compare", "--cases", str(S / "cases.jsonl"), str(S / "runs" / "prompt_a.jsonl"),
               str(S / "runs" / f"{b}.jsonl"), "--json", str(js), *extra])
    assert rc == code
    assert json.loads(js.read_text()) == json.loads((S / "expected" / f"{name}.json").read_text())
    text = capsys.readouterr().out
    assert text.strip() == (S / "expected" / f"{name}.txt").read_text().strip()


def test_regrade_command(tmp_path, capsys):
    out = tmp_path / "rg.jsonl"
    assert main(["regrade", "--cases", str(S / "cases.jsonl"), str(S / "runs" / "prompt_a.jsonl"), "--out", str(out)]) == 0
    assert "0 changed" in capsys.readouterr().out


def test_errors_exit_2(tmp_path, capsys):
    assert main(["compare", "--cases", str(tmp_path / "missing.jsonl"), "a", "b"]) == 2
    bad = tmp_path / "bad.jsonl"
    bad.write_text('{"id": "x", "input": "q", "expected": 1, "grader": {"type": "weird"}}\n')
    assert main(["compare", "--cases", str(bad), "a", "b"]) == 2
    assert "unknown grader" in capsys.readouterr().err


def test_simulate_small(tmp_path):
    out = tmp_path / "cal.md"
    assert main(["simulate", "--trials", "20", "--out", str(out)]) == 0
    assert "| mixed_null |" in out.read_text()
