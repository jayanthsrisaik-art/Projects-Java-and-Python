import json

import pytest

from critpath.model import SpanError, build_traces, load_jsonl, parse_span

from helpers import S

GOOD = {"trace_id": "t", "span_id": "a", "parent_span_id": None, "service": "web", "name": "GET /",
        "kind": "server", "start_us": 0, "end_us": 10}


def test_parse_good_and_empty_parent():
    s = parse_span(dict(GOOD, parent_span_id=""))
    assert s.parent_id is None and s.op == "web:GET /" and s.duration == 10


@pytest.mark.parametrize("patch,msg", [
    ({"kind": "rpc"}, "kind"),
    ({"end_us": -1}, "before"),
    ({"start_us": 1.5}, "integer"),
    ({"start_us": True}, "integer"),
    ({"service": ""}, "service"),
    ({"parent_span_id": "a"}, "own parent"),
    ({"parent_span_id": 3}, "parent_span_id"),
])
def test_parse_rejects(patch, msg):
    with pytest.raises(SpanError, match=msg):
        parse_span(dict(GOOD, **patch))


def test_parse_missing_field():
    rec = dict(GOOD)
    del rec["end_us"]
    with pytest.raises(SpanError, match="end_us"):
        parse_span(rec)


def test_build_traces_reports_problems(tmp_path):
    p = tmp_path / "x.jsonl"
    p.write_text("\n".join([
        json.dumps(GOOD),
        json.dumps(dict(GOOD, span_id="b", parent_span_id="a", name="child")),
        json.dumps(dict(GOOD, span_id="c", parent_span_id="missing")),
        "{oops",
        "",
    ]))
    spans, problems = load_jsonl(str(p))
    assert len(spans) == 3 and len(problems) == 1 and "line 4" in str(problems[0])
    traces, problems = build_traces(spans)
    assert len(traces) == 1
    assert traces[0].unreachable == ["c"]
    assert traces[0].walk() == ["a", "b"]
    assert any("not connected" in str(p) for p in problems)


def test_cycle_is_unreachable():
    spans = [S("r", None, "w", "root", "server", 0, 10), S("x", "y", "w", "x", "internal", 1, 2),
             S("y", "x", "w", "y", "internal", 1, 2)]
    traces, problems = build_traces(spans)
    assert traces[0].unreachable == ["x", "y"] and problems


def test_multiple_roots_and_duplicates_skip_trace():
    spans = [S("a", None, "w", "r", "server", 0, 1, "t1"), S("b", None, "w", "r", "server", 0, 1, "t1"),
             S("a", None, "w", "r", "server", 0, 1, "t2"), S("a", None, "w", "r", "server", 0, 1, "t2")]
    traces, problems = build_traces(spans)
    assert traces == [] and len(problems) == 2
