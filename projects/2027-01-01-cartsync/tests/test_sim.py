from cartsync.sim import Config, SCENARIOS, STRATEGIES, run_all, run_one, report

SMALL = Config(duration_ms=8 * 60_000)


def test_cartsync_never_loses_edits_or_taps_under_skew():
    for seed in range(4):
        for skews in ([0, 0, 0, 0], [180_000, 0, -30_000, 5_000], [-180_000, 0, 0, 0]):
            r = run_one(seed, "cartsync", skews, SMALL)
            assert r["overwritten"] == 0 and r["qty_error"] == 0 and r["converged"]
            assert r["writes"] > 50 and r["conflict_fields"] > 0


def test_baselines_lose_data_somewhere():
    whole = [run_one(s, "whole_item", [0] * 4, SMALL) for s in range(4)]
    wall = [run_one(s, "wallclock", [0] * 4, SMALL) for s in range(4)]
    assert sum(r["overwritten"] for r in whole) > 0
    assert sum(r["qty_error"] for r in wall) > 0


def test_deterministic():
    assert run_one(5, "cartsync", [1000, 0, 0, 0], SMALL) == run_one(5, "cartsync", [1000, 0, 0, 0], SMALL)


def test_report_has_every_cell():
    text = report(run_all(seeds=1, cfg=SMALL), seeds=1)
    for scen in SCENARIOS:
        assert f"## {scen}" in text
    assert text.count("| cartsync |") == len(SCENARIOS)
    assert len(STRATEGIES) == 4
