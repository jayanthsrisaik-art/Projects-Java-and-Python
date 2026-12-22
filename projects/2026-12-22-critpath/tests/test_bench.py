from critpath import bench


def test_small_benchmark_shape():
    attr = bench.attribution((1,), 60)
    full_batch = [r for r in attr if r["topology"] == "full" and r["method"] == "batch"]
    assert all(r["op_tv_pct"] < 1e-9 for r in full_batch)
    none25 = next(r for r in attr if r["topology"] == "full" and r["method"] == "none" and r["skew_ms"] == 25)
    assert none25["op_tv_pct"] > 10
    sp = bench.speedup((1,), 80)
    assert sp["picks"]["critical_batch"]["pick"] == sp["best"]
    assert sp["picks"]["inclusive"]["regret_ms"] > 0
