import json
import os
import random
from dataclasses import replace

import pytest

from fencelock.bench import run_bench, summarise
from fencelock.sim import SCENARIOS, STRATEGIES, SimConfig, config_from_dict, simulate

HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLES = os.path.join(HERE, "..", "samples")
SHORT = 10.0


def test_simulation_is_deterministic():
    cfg = replace(SCENARIOS["gc-pauses"], duration=SHORT)
    assert simulate("lease", cfg, 7).as_dict() == simulate("lease", cfg, 7).as_dict()


def test_sample_input_reproduces_expected_output():
    with open(os.path.join(SAMPLES, "sim_input.json")) as f:
        spec = json.load(f)
    with open(os.path.join(SAMPLES, "sim_expected.json")) as f:
        expected = json.load(f)
    m = simulate(spec["strategy"], config_from_dict(spec), spec["seed"], spec["scenario"])
    assert m.as_dict() == expected


def test_calm_scenario_no_lock_loses_but_every_locking_strategy_is_exact():
    cfg = replace(SCENARIOS["calm"], duration=SHORT)
    assert simulate("no-lock", cfg, 0).lost_updates > 0
    for s in STRATEGIES:
        if s != "no-lock":
            m = simulate(s, cfg, 0)
            assert m.lost_updates == 0 and m.acked > 0


def test_lease_alone_loses_updates_under_pauses():
    cfg = replace(SCENARIOS["gc-pauses"], duration=SHORT)
    assert sum(simulate("lease", cfg, s).lost_updates for s in range(5)) > 0


def test_write_only_fencing_can_lose_updates_on_slow_network():
    # seed/config taken from samples/sim_input.json, where a loss is recorded
    with open(os.path.join(SAMPLES, "sim_input.json")) as f:
        spec = json.load(f)
    assert simulate("fence-writes", config_from_dict(spec), spec["seed"]).lost_updates > 0


@pytest.mark.parametrize("strategy", ["fence-rw", "check+fence-rw"])
def test_fenced_read_modify_write_never_loses_updates_on_random_fault_mixes(strategy):
    rng = random.Random(2026)
    for i in range(25):
        cfg = SimConfig(
            workers=rng.randint(2, 8),
            duration=5.0,
            ttl=rng.choice([0.05, 0.2, 0.5]),
            net_spike_p=rng.choice([0.0, 0.05, 0.2]),
            pause_p=rng.choice([0.0, 0.1, 0.3]),
            clock_drift=rng.choice([0.0, 0.3, 0.9]),
        )
        m = simulate(strategy, cfg, i)
        assert m.lost_updates == 0, (cfg, m)
        assert m.acked == m.final_value


def test_metrics_are_consistent():
    cfg = replace(SCENARIOS["gc-pauses"], duration=SHORT)
    for s in STRATEGIES:
        m = simulate(s, cfg, 1)
        assert m.lost_updates == m.acked - m.final_value
        assert m.lost_updates >= 0
        if not STRATEGIES[s].client_check:
            assert m.client_aborts == 0
        if not STRATEGIES[s].fence_reads:
            assert m.rejected_reads == 0
        if not (STRATEGIES[s].fence_reads or STRATEGIES[s].fence_writes):
            assert m.rejected_writes == 0


def test_bench_summary_shape():
    rows = run_bench([0, 1], duration=3.0)
    assert len(rows) == len(SCENARIOS) * len(STRATEGIES) * 2
    summ = summarise(rows)
    assert len(summ) == len(SCENARIOS) * len(STRATEGIES)
    for s in summ:
        if s["strategy"] in ("fence-rw", "check+fence-rw"):
            assert s["lost_updates"] == 0
