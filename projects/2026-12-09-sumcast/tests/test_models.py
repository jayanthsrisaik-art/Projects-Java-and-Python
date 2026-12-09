import numpy as np
import pandas as pd
import pytest

from sumcast.backtest import backtest
from sumcast.base import RidgeDirect, SeasonalNaive
from sumcast.cli import forecast_frame
from sumcast.hierarchy import panel_from_frame
from sumcast.metrics import rmsse, seasonal_scale, wape


def test_seasonal_naive_repeats_last_week():
    hist = np.arange(21, dtype=float).reshape(-1, 1)
    out = SeasonalNaive().predict(hist, 10)
    np.testing.assert_allclose(out[:, 0], [14, 15, 16, 17, 18, 19, 20, 14, 15, 16])


def test_metrics_known_values():
    train = np.array([[0.0], [0], [1], [2], [3], [4], [5], [6], [7], [8], [9]])  # leading zeros skipped
    # from day 2: 1..9; seasonal diffs over 7: (8-1),(9-2) = 7 each -> mse 49
    np.testing.assert_allclose(seasonal_scale(train), [49.0])
    np.testing.assert_allclose(rmsse(np.array([[10.0], [10]]), np.array([[3.0], [17]]), np.array([49.0])), [1.0])
    np.testing.assert_allclose(wape(np.array([[10.0], [30]]), np.array([[12.0], [26]])), [0.15])


def test_ridge_rejects_short_history():
    with pytest.raises(ValueError, match="training history"):
        RidgeDirect().fit(np.ones((50, 2)), 14)


def test_forecast_ignores_data_after_origin(small_panel):
    """Leakage guard: changing every value from the origin onward must not move any forecast."""
    df = pd.DataFrame(
        {
            "date": np.repeat(small_panel.dates.strftime("%Y-%m-%d"), small_panel.hierarchy.n_bottom),
            "store": np.tile(small_panel.hierarchy.stores, len(small_panel.dates)),
            "region": np.tile(small_panel.hierarchy.store_region, len(small_panel.dates)),
            "sales": small_panel.bottom.ravel(),
        }
    )
    origin = small_panel.dates[520]
    a, info = forecast_frame(panel_from_frame(df), origin=origin.strftime("%Y-%m-%d"))
    df2 = df.copy()
    later = pd.to_datetime(df2["date"]) >= origin
    df2.loc[later, "sales"] = df2.loc[later, "sales"] * 5 + 1000
    b, _ = forecast_frame(panel_from_frame(df2), origin=origin.strftime("%Y-%m-%d"))
    pd.testing.assert_frame_equal(a, b)
    assert info["training_days"] == 520
    assert a["date"].min() == origin.strftime("%Y-%m-%d")


def test_ridge_beats_seasonal_naive_and_reconciliation_is_coherent(small_panel):
    sn = backtest(small_panel, "snaive", test_days=84)
    rg = backtest(small_panel, "ridge", test_days=84)
    assert rg.level_rmsse["base"]["all"] < sn.level_rmsse["base"]["all"]
    # ridge base forecasts are fitted per series, so they do not add up ...
    assert rg.max_coherence_gap["base"] > 0.01
    # ... while every reconciliation method's forecasts do
    for m, gap in rg.max_coherence_gap.items():
        if m != "base":
            assert gap < 1e-9, m
    # seasonal-naive forecasts are already coherent, so projections change nothing
    for m in ("ols", "wls_struct", "wls_var", "mint_shrink"):
        np.testing.assert_allclose(sn.per_series[m], sn.per_series["base"], rtol=1e-8)
    assert "mint_sample" in sn.skipped


def test_backtest_validates_split(small_panel):
    with pytest.raises(ValueError, match="longer than the data"):
        backtest(small_panel, test_days=10_000)
    with pytest.raises(ValueError, match="one horizon"):
        backtest(small_panel, test_days=7, horizon=14)
