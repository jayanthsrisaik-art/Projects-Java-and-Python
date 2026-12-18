from rentfair import bench


def test_bench_small_run_shape_and_invariants():
    rep = bench.evaluate(households=60, seed=1, sizes=(3, 5))
    for n, s in rep["by_size"].items():
        r = s["rules"]
        assert r["maximin"]["worst_envy_dollars"] <= 0.01
        assert r["maximin-allow-negative"]["worst_envy_dollars"] <= 0.01
        assert r["equal"]["share_with_envy_over_1c"] > 0.3
        assert r["maximin"]["mean_min_utility_dollars"] >= r["ef-favour-first"]["mean_min_utility_dollars"] - 0.01
        assert r["maximin"]["mean_min_utility_dollars"] <= r["maximin-allow-negative"]["mean_min_utility_dollars"] + 0.01
    md = bench.to_markdown(rep)
    assert "| maximin |" in md


def test_bench_is_deterministic():
    a = bench.evaluate(households=20, seed=4, sizes=(4,))
    b = bench.evaluate(households=20, seed=4, sizes=(4,))
    a.pop("solve_ms_median"); a.pop("solve_ms_p99"); b.pop("solve_ms_median"); b.pop("solve_ms_p99")
    assert a == b
