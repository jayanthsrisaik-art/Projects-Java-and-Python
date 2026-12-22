import math

from critpath.model import Span, build_traces
from critpath.path import critical_path
from critpath.skew import collect_edges, corrected_times, estimate_offsets, jaeger_adjust, times_for
from critpath.synth import PARTIAL, checkout_topology, random_offsets, simulate

from helpers import S, one_trace


def _traces(root, n, seed, offs):
    sts = simulate(root, n, seed, offsets=offs)
    traces, problems = build_traces([s for t in sts for s in t.spans])
    assert not problems
    by_id = {t.trace_id: t for t in traces}
    return [by_id[s.trace_id] for s in sts], sts


def test_rpc_bounds_and_estimate():
    tr = one_trace(S("r", None, "w", "root", "server", 0, 100),
                   S("c", "r", "w", "call", "client", 10, 50),
                   S("s", "c", "api", "x", "server", 1012, 1048))  # api clock +1000us, 2us each way
    (e,) = collect_edges([tr]).values()
    assert (e.lo, e.hi) == (998, 1002) and e.estimate() == 1000
    m = estimate_offsets([tr])
    assert m.reference == "w" and m.offsets["api"] == 1000
    assert corrected_times(tr, m)["s"] == (12, 48)


def test_batch_recovers_offsets_full_topology():
    root = checkout_topology()
    offs = random_offsets(root, 25, seed=3)
    traces, _ = _traces(root, 300, 3, offs)
    m = estimate_offsets(traces)
    for svc, est in m.offsets.items():
        if svc != "email":
            assert abs(est - (offs[svc] - offs["gateway"])) < 50  # < 0.05 ms
    # messaging-only edge: upper bound, overestimates by the minimum queue delay (>= 2 ms)
    edge = next(e for e in m.edges if "email" in (e.a, e.b))
    assert edge.rpc_pairs == 0 and math.isinf(edge.lo)


def test_batch_result_is_invariant_to_true_offsets():
    root = checkout_topology(PARTIAL)
    a, _ = _traces(root, 150, 9, {})
    b, _ = _traces(root, 150, 9, random_offsets(root, 25, seed=9))
    for ta, tb, tma, tmb in zip(a, b, times_for(a, "batch"), times_for(b, "batch")):
        ra, rb = critical_path(ta, tma), critical_path(tb, tmb)
        assert ra.per_span.keys() == rb.per_span.keys()
        assert all(abs(ra.per_span[k] - rb.per_span[k]) < 1e-6 for k in ra.per_span)


def test_skew_breaks_raw_but_not_corrected():
    root = checkout_topology()
    offs = random_offsets(root, 25, seed=1)
    traces, sts = _traces(root, 100, 1, offs)
    wrong_raw = wrong_batch = 0
    for tr, tm_raw, tm_b, st in zip(traces, times_for(traces, "none"), times_for(traces, "batch"), sts):
        wrong_raw += {k: v for k, v in critical_path(tr, tm_raw).per_span.items() if v} != st.truth
        res = critical_path(tr, tm_b)
        wrong_batch += any(abs(res.per_span.get(k, 0) - st.truth.get(k, 0)) > 1e-6
                           for k in set(res.per_span) | set(st.truth))
    assert wrong_raw > 50 and wrong_batch == 0


def test_jaeger_only_moves_leaking_children():
    tr = one_trace(S("r", None, "w", "root", "server", 0, 100),
                   S("c1", "r", "w", "call", "client", 10, 50),
                   S("s1", "c1", "a", "x", "server", 12, 48),     # inside: untouched
                   S("c2", "r", "w", "call", "client", 50, 90),
                   S("s2", "c2", "b", "y", "server", 500, 520),   # outside: centred
                   S("i2", "s2", "b", "z", "internal", 505, 510))  # same host: moves with s2
    t = jaeger_adjust(tr)
    assert t["s1"] == (12, 48)
    assert t["s2"] == (60, 80) and t["i2"] == (65, 70)


def test_inconsistent_edge_falls_back_to_median():
    spans = []
    for i, shift in enumerate((0, 0, 30)):  # third trace: clock jumped 30us
        tid = f"t{i}"
        spans += [Span(tid, "r", None, "w", "root", "server", 0, 100),
                  Span(tid, "c", "r", "w", "call", "client", 10, 50),
                  Span(tid, "s", "c", "a", "x", "server", 11 + shift, 49 + shift)]
    traces, _ = build_traces(spans)
    m = estimate_offsets(traces)
    (e,) = m.edges
    assert not e.consistent and e.estimate() == 0


def test_unanchored_service_reported():
    spans = [Span("t", "r", None, "w", "root", "server", 0, 100),
             Span("o", "r2", None, "x", "other", "server", 0, 10)]
    traces, _ = build_traces(spans)
    m = estimate_offsets(traces)
    assert m.reference == "w" and m.unanchored == ["x"]
