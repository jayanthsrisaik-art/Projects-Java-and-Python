from critpath.model import Span, build_traces


def S(sid, parent, service, name, kind, start, end, trace="t1"):
    return Span(trace, sid, parent, service, name, kind, start, end)


def one_trace(*spans):
    traces, problems = build_traces(spans)
    assert len(traces) == 1, problems
    return traces[0]
