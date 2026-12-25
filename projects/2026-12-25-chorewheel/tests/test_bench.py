from chorewheel.bench import simulate, summarize


def test_simulation_is_deterministic():
    assert simulate("balanced", 3, weeks=6) == simulate("balanced", 3, weeks=6)


def test_balanced_is_fairer_than_baselines_on_short_runs():
    rows = {r["planner"]: r for r in summarize(
        [simulate(p, s, weeks=8, stickiness=st) for p, st in
         [("wheel", 0), ("round_robin", 0), ("balanced", 0), ("balanced", 15)] for s in (1, 2)])}
    assert rows["balanced"]["final_max_abs"] < rows["round_robin"]["final_max_abs"]
    assert rows["balanced"]["final_max_abs"] < rows["wheel"]["final_max_abs"]
    assert rows["balanced"]["final_max_abs"] <= 60  # largest chore in the synthetic house
    assert rows["balanced+sticky15"]["churn"] < rows["balanced"]["churn"]
