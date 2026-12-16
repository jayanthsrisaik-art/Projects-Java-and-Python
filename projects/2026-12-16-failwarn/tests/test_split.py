import pandas as pd

from failwarn.split import machine_time_split


def test_split_is_disjoint_purged_and_reproducible(fleet):
    frame = fleet.telemetry[["machine_id", "date"]]
    cutoff = pd.Timestamp("2025-08-01")
    sp = machine_time_split(frame, cutoff, horizon=7, val_days=60, seed=5)
    h = pd.Timedelta(days=7)
    fit, val, test = frame[sp.fit], frame[sp.val], frame[sp.test]
    assert set(fit["machine_id"]).isdisjoint(sp.test_machines)
    assert set(val["machine_id"]).isdisjoint(sp.test_machines)
    assert set(test["machine_id"]) <= set(sp.test_machines)
    assert (fit["date"] + h <= sp.val_start).all()
    assert (val["date"] > sp.val_start).all() and (val["date"] + h <= cutoff).all()
    assert (test["date"] > cutoff).all()
    assert not (sp.fit & sp.val).any() and not (sp.val & sp.test).any()
    assert len(sp.test_machines) == 18  # 30% of 60
    again = machine_time_split(frame, cutoff, horizon=7, val_days=60, seed=5)
    assert again.test_machines == sp.test_machines
    other = machine_time_split(frame, cutoff, horizon=7, val_days=60, seed=6)
    assert other.test_machines != sp.test_machines
