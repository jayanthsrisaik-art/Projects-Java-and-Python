from failwarn.evaluate import report, run_seed


def test_learned_models_beat_rules_and_leaks_inflate_scores():
    r = run_seed(seed=21, n_machines=250, n_days=600)
    m = r["models"]
    cal, vib = m["calendar rule (days since service)"], m["vibration threshold (7d mean)"]
    gbm, logit = m["gradient boosting"], m["logistic regression"]
    for learned in (gbm, logit):
        assert learned["pr_auc"] > 2 * max(cal["pr_auc"], vib["pr_auc"])
    assert gbm["event_recall"] > max(cal["event_recall"], vib["event_recall"])
    # sudden failures are not predictable from wear-driven sensors
    assert gbm.get("recall_sudden", 0.0) <= 0.35
    assert r["leakage"]["random row split"]["pr_auc"] > gbm["pr_auc"]
    # thresholds were chosen on validation; test workload should be near the budget
    assert gbm["alerts_per_1000_machine_days"] < 2 * r["budget_per_1000"]
    assert "Leakage demonstrations" in report([r])
