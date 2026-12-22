from critpath.synth import checkout_topology, random_offsets, server_ops, simulate


def test_deterministic_and_truth_sums_to_latency():
    root = checkout_topology()
    a, b = simulate(root, 20, 4), simulate(root, 20, 4)
    assert [t.spans for t in a] == [t.spans for t in b]
    for t in a:
        assert sum(t.truth.values()) == t.latency


def test_speedup_replays_same_requests():
    root = checkout_topology()
    base = simulate(root, 50, 2)
    same = simulate(root, 50, 2, speedup={"tax:calc": 1.0})
    fast = simulate(root, 50, 2, speedup={"tax:calc": 0.5})
    assert [t.latency for t in base] == [t.latency for t in same]
    assert all(f.latency <= b.latency for f, b in zip(fast, base))
    assert sum(b.latency - f.latency for f, b in zip(fast, base)) > 0


def test_offsets_only_change_timestamps():
    root = checkout_topology()
    offs = random_offsets(root, 25, 1)
    plain, skewed = simulate(root, 5, 1), simulate(root, 5, 1, offsets=offs)
    for p, s in zip(plain, skewed):
        assert p.truth == s.truth and p.latency == s.latency
        sp = {x.span_id: x for x in p.spans}
        for x in s.spans:
            assert x.start - sp[x.span_id].start == offs[x.service]


def test_ops_listed():
    assert "tax:calc" in server_ops(checkout_topology()) and len(server_ops(checkout_topology())) == 10
