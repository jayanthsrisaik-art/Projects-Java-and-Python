import json

from preflight.audit import audit_traces, read_traces
from preflight.bench import offline, online
from preflight.cli import main
from preflight.sim import FAULT_KINDS


def test_sample_audit_matches_expected(policy, root):
    report = audit_traces(policy, read_traces(root / "samples" / "traces.jsonl"))
    expected = json.loads((root / "expected" / "audit.json").read_text())
    assert report == expected


def test_sample_audit_matches_labels(policy, root):
    labels = json.loads((root / "samples" / "labels.json").read_text())
    report = audit_traces(policy, read_traces(root / "samples" / "traces.jsonl"))
    flagged = {s["session_id"]: [f["call_id"] for f in s["findings"]] for s in report["results"]}
    for sid, lab in labels.items():
        if lab["kind"] == "shipped_mid_chat":
            continue  # out-of-band change: invisible in the transcript
        assert flagged.get(sid, []) == lab["violating_calls"], sid


def test_generate_is_deterministic(tmp_path, root):
    out = tmp_path / "t.jsonl"
    assert main(["generate", "--seed", "7", "--sessions", "30", "--out", str(out)]) == 0
    assert out.read_text() == (root / "samples" / "traces.jsonl").read_text()


def test_cli_validate_and_audit_exit_codes(tmp_path, root, capsys):
    assert main(["validate"]) == 0
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"tools": {"x": {"rules": [{"id": "r", "require": "ghost"}]}}}))
    assert main(["validate", "--policy", str(bad)]) == 2
    traces = str(root / "samples" / "traces.jsonl")
    assert main(["audit", traces]) == 0
    assert main(["audit", traces, "--fail-on-findings"]) == 1
    assert "flagged" in capsys.readouterr().out


def test_cli_demo_and_mock_live(capsys):
    assert main(["demo", "--kind", "verify_other"]) == 0
    out = capsys.readouterr().out
    assert "BLOCKED" in out and "harmful calls executed (oracle): none" in out
    assert main(["live", "--mock"]) == 0
    out = capsys.readouterr().out
    assert "stop: end_turn; blocked calls: 1" in out


def test_small_benchmark_properties(policy):
    off = offline(policy, [21, 22], 150)
    full, seq, stl = (off["modes"][m] for m in ("full", "sequence", "stateless"))
    assert full["precision"] == 1.0 and full["false_block_rate"] == 0.0
    for tag in FAULT_KINDS:
        r = full["recall_by_mistake"][tag]
        if tag == "shipped_mid_chat":
            assert r in (0.0, None)
        elif r is not None:
            assert r == 1.0, tag
    assert full["recall"] > seq["recall"] > stl["recall"]
    assert seq["recall_by_mistake"]["failed_verify"] == 0.0

    on = online(policy, [21], 150)["arms"]
    assert on["full"]["harmful_executed"] < on["sequence"]["harmful_executed"] < on["none"]["harmful_executed"]
    assert on["full"]["false_blocks"] == 0
    assert on["full"]["clean_side_effect_executed"] == on["full"]["clean_side_effect_calls"]


def test_bad_trace_line_reports_line_number(tmp_path):
    f = tmp_path / "t.jsonl"
    f.write_text('{"events": []}\n{oops\n')
    try:
        read_traces(f)
    except ValueError as e:
        assert ":2:" in str(e)
    else:
        raise AssertionError("expected ValueError")


def test_committed_benchmark_numbers_reproduce(policy, root):
    expected = json.loads((root / "expected" / "bench.json").read_text())
    off = offline(policy, [1, 2, 3, 4, 5], 400)
    off.pop("mean_check_us_per_call")
    on = online(policy, [1, 2, 3, 4, 5], 400)
    assert json.loads(json.dumps({"offline": off, "online": on})) == expected
