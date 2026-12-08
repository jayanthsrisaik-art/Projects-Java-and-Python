import json
from pathlib import Path

import pytest

from retrystorm.sim import (
    PolicySpec,
    Scenario,
    Simulation,
    load_policies,
    load_scenario,
    recovery_time,
    simulate,
    success_series,
)

ROOT = Path(__file__).resolve().parents[1]
SMALL = ROOT / "samples/smoke/brownout_small.json"
POLICIES = {p.name: p for p in load_policies(ROOT / "samples/policies.json")}


def run_sim(scenario, spec, seed=1):
    sim = Simulation(scenario, spec, seed)
    res = sim.run()
    return sim, res


@pytest.fixture(scope="module")
def small():
    return load_scenario(SMALL)


@pytest.mark.parametrize("name", sorted(POLICIES))
def test_every_call_resolves_and_accounting_balances(small, name):
    sim, res = run_sim(small, POLICIES[name])
    assert all(c.outcome is not None for c in sim.calls)
    assert sum(res["outcomes"].values()) == res["calls"] == len(sim.calls)
    # attempts the server saw == attempts the clients made
    assert sim.attempts_sent == sum(c.state.attempts for c in sim.calls)
    assert max(c.state.attempts for c in sim.calls) <= POLICIES[name].max_attempts
    # a success can never be later than the call deadline
    for c in sim.calls:
        if c.outcome == "success":
            assert c.finished - c.arrived <= small.call_deadline + 1e-9
    assert sim.idle == small.workers and sim._qlen() == 0  # fully drained


def test_deterministic_for_a_seed(small):
    a = simulate(small, POLICIES["jitter+breaker"], 7)
    b = simulate(small, POLICIES["jitter+breaker"], 7)
    c = simulate(small, POLICIES["jitter+breaker"], 8)
    assert a == b
    assert a != c


def test_policies_share_the_same_arrivals(small):
    counts = {simulate(small, p, 3)["calls"] for p in POLICIES.values()}
    assert len(counts) == 1


def test_healthy_service_everything_succeeds_first_time():
    sc = Scenario(name="calm", duration=20, arrival_rate=50)
    res = simulate(sc, POLICIES["naive"], 1)
    assert res["success_rate"] == 1.0
    assert res["amplification"] == 1.0
    assert res["wasted_work_share"] == 0.0


def test_total_failure_without_retries():
    sc = Scenario(name="down", duration=10, arrival_rate=50, base_error_rate=1.0)
    res = simulate(sc, POLICIES["no-retry"], 1)
    assert res["success_rate"] == 0.0 and res["amplification"] == 1.0
    res4 = simulate(sc, POLICIES["naive"], 1)
    assert res4["success_rate"] == 0.0 and res4["amplification"] == 4.0


def test_full_queue_rejects_and_retry_after_is_honoured():
    sc = Scenario(name="tiny", duration=5, arrival_rate=100, workers=1, service_mean=0.05,
                  queue_limit=0, reject_retry_after=0.5)
    spec = PolicySpec(name="p", max_attempts=2)
    sim, res = run_sim(sc, spec)
    assert res["rejected_queue_full"] > 0
    # every retry of a rejected attempt waited >= Retry-After, so no call that
    # retried can finish faster than 0.5 s
    retried = [c for c in sim.calls if c.state.attempts == 2 and c.outcome == "success"]
    assert retried and all(c.finished - c.arrived >= 0.5 for c in retried)


def test_retry_budget_bounds_amplification(small):
    spec = POLICIES["jitter+budget"]
    res = simulate(small, spec, 2)
    b = spec.budget
    bound = 1 + b["ratio"] + (b["cap"] + b["min_per_sec"] * (small.duration + small.call_deadline)) / res["calls"]
    assert res["amplification"] <= bound


def test_deadline_propagation_drops_expired_work(small):
    plain = simulate(small, POLICIES["no-retry"], 1)
    prop = simulate(small, POLICIES["no-retry+deadline"], 1)
    assert plain["dropped_expired"] == 0
    assert prop["dropped_expired"] > 0
    assert prop["wasted_work_share"] < plain["wasted_work_share"]


def test_metastable_storm_vs_bounded_retries(small):
    """Measured behaviour this project is about (seeds 1-3 on the small brownout)."""
    for seed in (1, 2, 3):
        naive = simulate(small, POLICIES["naive"], seed)
        safe = simulate(small, POLICIES["jitter+budget+deadline"], seed)
        assert naive["recovery_s"] is None  # never re-stabilises after the trigger ends
        assert naive["amplification"] > 2.5
        assert safe["recovery_s"] is not None and safe["recovery_s"] <= 2
        assert safe["amplification"] < 1.1


@pytest.mark.parametrize("policy", ["no-retry", "naive", "jitter+budget+deadline"])
def test_golden_sample_outputs(policy):
    from retrystorm.cli import main
    import contextlib, io

    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        assert main(["run", "--scenario", str(SMALL), "--policies", str(ROOT / "samples/policies.json"),
                     "--policy", policy, "--seed", "1"]) == 0
    expected = json.loads((ROOT / f"samples/expected/brownout_small__{policy}__seed1.json").read_text())
    assert json.loads(buf.getvalue()) == expected


def test_recovery_time_rules():
    s = [1, 1, 0, 0, 0.5, 1, 0.95, 1, 1, 1]
    assert recovery_time(s, incident_end=2, threshold=0.9) == 3.0  # last bad bucket is 4
    assert recovery_time(s, incident_end=5, threshold=0.9) == 0.0
    assert recovery_time([1, 0, 0], incident_end=1, threshold=0.9) is None  # still bad at the end
    assert recovery_time([1, None, 1], incident_end=0, threshold=0.9) == 0.0  # empty bucket ignored


def test_success_series_buckets_by_arrival():
    class C:
        def __init__(self, t, o):
            self.arrived, self.outcome = t, o
    calls = [C(0.1, "success"), C(0.9, "deadline"), C(2.5, "success"), C(9.0, "success")]
    assert success_series(calls, 3.0) == [0.5, None, 1.0]


@pytest.mark.parametrize("bad", [
    dict(duration=0), dict(workers=0), dict(attempt_timeout=0),
    dict(incidents=[{"start": 5, "end": 5, "slowdown": 2}]),
    dict(incidents=[{"start": 0, "end": 5, "error_rate": 1.5}]),
])
def test_scenario_validation(bad):
    with pytest.raises(ValueError):
        Scenario.from_dict({"name": "x", **bad})


def test_duplicate_policy_names_rejected(tmp_path):
    p = tmp_path / "p.json"
    p.write_text(json.dumps({"policies": [{"name": "a"}, {"name": "a"}]}))
    with pytest.raises(ValueError):
        load_policies(p)
