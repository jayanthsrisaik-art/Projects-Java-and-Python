import numpy as np
import pandas as pd

from failwarn.labels import make_labels

D0 = pd.Timestamp("2025-01-01")


def day(n):
    return D0 + pd.Timedelta(days=n)


def tel(machine, days):
    return pd.DataFrame({"machine_id": machine, "date": [day(d) for d in days]})


def test_positive_window_and_boundaries():
    t = tel("m1", [d for d in range(0, 21) if d not in (10, 11, 12)])
    f = pd.DataFrame({"machine_id": ["m1"], "date": [day(10)]})
    lab = make_labels(t, f, horizon=3, observed_until=day(20)).set_index(t["date"].dt.day - 1)
    assert lab.loc[[7, 8, 9], "y"].tolist() == [1.0, 1.0, 1.0]  # d+3 == 10 is included
    assert lab.loc[6, "y"] == 0.0
    assert lab.loc[7, "days_to_failure"] == 3
    # after the repair there is no further failure: negative while the window is observed
    assert lab.loc[13, "y"] == 0.0
    assert lab.loc[17, "y"] == 0.0  # 17 + 3 == 20 == observed_until
    assert np.isnan(lab.loc[18, "y"]) and np.isnan(lab.loc[20, "y"])


def test_failure_near_end_still_labels_positive():
    t = tel("m1", range(0, 10))
    f = pd.DataFrame({"machine_id": ["m1"], "date": [day(10)]})
    lab = make_labels(t, f, horizon=5, observed_until=day(10))
    assert lab.loc[lab["date"] >= day(5), "y"].eq(1.0).all()
    assert lab.loc[lab["date"] < day(5), "y"].eq(0.0).all()


def test_failures_do_not_leak_across_machines():
    t = pd.concat([tel("a", range(0, 10)), tel("b", range(0, 10))], ignore_index=True)
    f = pd.DataFrame({"machine_id": ["a"], "date": [day(10)]})
    lab = make_labels(t, f, horizon=2, observed_until=day(30))
    assert lab.loc[lab["machine_id"] == "b", "y"].eq(0.0).all()
    assert lab.loc[lab["machine_id"] == "a", "y"].sum() == 2


def test_default_observed_until_marks_tail_unknown(fleet):
    lab = make_labels(fleet.telemetry, fleet.failures, horizon=7)
    end = max(fleet.telemetry["date"].max(), fleet.failures["date"].max())
    tail = lab["date"] + pd.Timedelta(days=7) > end
    assert lab.loc[tail & lab["y"].ne(1.0), "y"].isna().all()
    assert lab.loc[~tail, "y"].notna().all()
