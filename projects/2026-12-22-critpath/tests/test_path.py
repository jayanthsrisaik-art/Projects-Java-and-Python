from critpath.model import build_traces
from critpath.path import critical_path
from critpath.skew import raw_times
from critpath.synth import PARTIAL, checkout_topology, simulate

from helpers import S, one_trace


def cp(tr):
    return critical_path(tr, raw_times(tr))


def test_sequential_children_all_on_path():
    tr = one_trace(S("r", None, "w", "root", "server", 0, 100),
                   S("a", "r", "w", "a", "internal", 10, 40),
                   S("b", "r", "w", "b", "internal", 40, 90))
    res = cp(tr)
    assert res.per_span == {"r": 20, "a": 30, "b": 50}


def test_parallel_children_slowest_wins():
    tr = one_trace(S("r", None, "w", "root", "server", 0, 100),
                   S("fast", "r", "w", "fast", "internal", 10, 30),
                   S("slow", "r", "w", "slow", "internal", 10, 80))
    res = cp(tr)
    assert res.per_span == {"r": 30, "slow": 70}
    assert res.self_time["r"] == 30


def test_overlapping_children_split_at_cursor():
    # b ends last; a overlaps b's start, so only a's part before b started is critical
    tr = one_trace(S("r", None, "w", "root", "server", 0, 100),
                   S("a", "r", "w", "a", "internal", 0, 60),
                   S("b", "r", "w", "b", "internal", 40, 100))
    res = cp(tr)
    assert res.per_span == {"a": 40, "b": 60}
    assert sum(res.per_span.values()) == res.latency


def test_nested_path_and_segments_cover_latency():
    tr = one_trace(S("r", None, "w", "root", "server", 0, 100),
                   S("c", "r", "w", "call api", "client", 10, 90),
                   S("s", "c", "api", "list", "server", 15, 85),
                   S("q", "s", "api", "db", "internal", 20, 60))
    res = cp(tr)
    assert res.per_span == {"r": 20, "c": 10, "s": 30, "q": 40}
    segs = sorted(res.segments, key=lambda x: x[1])
    assert segs[0][1] == 0 and segs[-1][2] == 100
    assert all(a[2] == b[1] for a, b in zip(segs, segs[1:]))  # contiguous, no overlap


def test_detached_consumer_and_fire_and_forget():
    tr = one_trace(S("r", None, "w", "root", "server", 0, 100),
                   S("p", "r", "w", "publish", "producer", 10, 12),
                   S("c", "p", "mail", "send", "consumer", 50, 400),
                   S("f", "r", "w", "audit", "internal", 100, 150))
    res = cp(tr)
    assert set(res.detached) == {"c", "f"}
    assert res.per_span == {"r": 98, "p": 2}


def test_children_are_clamped_into_parent():
    # server span leaks 5us past its client span (residual skew): clamp, never exceed latency
    tr = one_trace(S("r", None, "w", "root", "server", 0, 100),
                   S("c", "r", "w", "call", "client", 10, 50),
                   S("s", "c", "api", "x", "server", 12, 55))
    res = cp(tr)
    assert res.per_span == {"r": 60, "c": 2, "s": 38}


def test_zero_length_child_ignored():
    tr = one_trace(S("r", None, "w", "root", "server", 0, 10), S("z", "r", "w", "z", "internal", 5, 5))
    assert cp(tr).per_span == {"r": 10}


def test_matches_simulator_truth_exactly_when_fully_instrumented():
    sts = simulate(checkout_topology(), 300, seed=11)
    traces, problems = build_traces([s for t in sts for s in t.spans])
    assert not problems
    by_id = {t.trace_id: t for t in traces}
    for st in sts:
        res = cp(by_id[st.trace_id])
        assert {k: v for k, v in res.per_span.items() if v} == st.truth


def test_path_always_sums_to_latency():
    sts = simulate(checkout_topology(PARTIAL), 200, seed=5)
    traces, _ = build_traces([s for t in sts for s in t.spans])
    for tr in traces:
        res = cp(tr)
        assert abs(sum(res.per_span.values()) - tr.latency) < 1e-6
        assert all(v >= 0 for v in res.per_span.values())
