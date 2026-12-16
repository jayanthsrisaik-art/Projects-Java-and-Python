import numpy as np
import pandas as pd
import pytest

from failwarn.features import FEATURES, build_features


def _truncate(fleet, until):
    return dict(
        telemetry=fleet.telemetry[fleet.telemetry["date"] <= until],
        failures=fleet.failures[fleet.failures["date"] <= until],
        maintenance=fleet.maintenance[fleet.maintenance["date"] <= until],
        machines=fleet.machines,
    )


def _max_abs_diff(full, part):
    keyed_full = full.set_index(["machine_id", "date"])[FEATURES]
    keyed_part = part.set_index(["machine_id", "date"])[FEATURES]
    a = keyed_full.loc[keyed_part.index].to_numpy()
    b = keyed_part.to_numpy()
    assert np.array_equal(np.isnan(a), np.isnan(b)), "NaN pattern changed"
    return np.nanmax(np.abs(a - b))


@pytest.mark.parametrize("cut_day", [120, 211])
def test_features_never_look_ahead(fleet, cut_day):
    until = pd.Timestamp("2025-01-01") + pd.Timedelta(days=cut_day)
    full = build_features(fleet.telemetry, fleet.failures, fleet.maintenance, fleet.machines)
    part = build_features(**_truncate(fleet, until))
    assert _max_abs_diff(full, part) < 1e-9


def test_centred_windows_are_caught_by_the_lookahead_check(fleet):
    until = pd.Timestamp("2025-01-01") + pd.Timedelta(days=150)
    full = build_features(
        fleet.telemetry, fleet.failures, fleet.maintenance, fleet.machines, center=True
    )
    part = build_features(**_truncate(fleet, until), center=True)
    with pytest.raises(AssertionError):
        assert _max_abs_diff(full, part) < 1e-9


def test_rolling_mean_matches_manual_and_resets_after_repair(fleet):
    feats = build_features(fleet.telemetry, fleet.failures, fleet.maintenance, fleet.machines)
    late = fleet.failures[
        fleet.failures["date"].between(pd.Timestamp("2025-03-15"), pd.Timestamp("2025-09-01"))
    ].iloc[0]
    m, f_date = late["machine_id"], late["date"]
    assert not ((fleet.failures["machine_id"] == m)
                & fleet.failures["date"].between(f_date - pd.Timedelta(days=40),
                                                 f_date - pd.Timedelta(days=1))).any()
    t = fleet.telemetry[fleet.telemetry["machine_id"] == m].set_index("date")
    fm = feats[feats["machine_id"] == m].set_index("date")

    # a day well before the failure: plain trailing 7-day mean
    d = f_date - pd.Timedelta(days=20)
    window = t.loc[d - pd.Timedelta(days=6): d, "vibration"].dropna()
    assert fm.loc[d, "vib_mean_7d"] == pytest.approx(window.mean())

    # first day back after the repair: the window holds only post-repair readings
    first_back = t.index[t.index > f_date].min()
    if np.isnan(t.loc[first_back, "vibration"]):
        assert np.isnan(fm.loc[first_back, "vib_max_3d"])
    else:
        assert fm.loc[first_back, "vib_max_3d"] == pytest.approx(t.loc[first_back, "vibration"])
    assert fm.loc[first_back, "days_since_repair"] == (first_back - f_date).days
    assert np.isnan(fm.loc[first_back, "vib_ratio_ref"])  # reference needs 7 readings


def test_feature_frame_shape_and_alignment(fleet):
    feats = build_features(fleet.telemetry, fleet.failures, fleet.maintenance, fleet.machines)
    assert feats.index.equals(fleet.telemetry.index)
    assert (feats["machine_id"] == fleet.telemetry["machine_id"]).all()
    assert (feats["date"] == fleet.telemetry["date"]).all()
    assert set(FEATURES) <= set(feats.columns)
    # healthy-baseline ratio should be close to 1 on average
    assert 0.95 < feats["vib_ratio_ref"].median() < 1.1
    # shuffled input produces identical features
    shuffled = fleet.telemetry.sample(frac=1.0, random_state=1)
    feats2 = build_features(shuffled, fleet.failures, fleet.maintenance, fleet.machines)
    pd.testing.assert_frame_equal(feats2.loc[feats.index, FEATURES], feats[FEATURES])
