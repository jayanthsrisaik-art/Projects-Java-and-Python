"""Base (unreconciled) forecasters, one independent model per series.

Every forecaster only ever sees ``history = y[:origin]``: the prediction API takes the
history array itself, so data after the forecast origin cannot reach it.
"""

from __future__ import annotations

import numpy as np
from sklearn.linear_model import Ridge

LAST_YEAR = 364  # 52 weeks keeps the weekday aligned


class SeasonalNaive:
    """Repeat the last observed week. Also the scale reference for RMSSE."""

    name = "snaive"

    def fit(self, y: np.ndarray, horizon: int) -> "SeasonalNaive":
        self.horizon = horizon
        self.residuals_ = y[7:] - y[:-7]
        return self

    def predict(self, history: np.ndarray, horizon: int) -> np.ndarray:
        if history.shape[0] < 7:
            raise ValueError("seasonal naive needs at least 7 days of history")
        last_week = history[-7:]
        reps = int(np.ceil(horizon / 7))
        return np.tile(last_week, (reps, 1))[:horizon]


def _features(y: np.ndarray, origins: np.ndarray, h: int, horizon: int) -> tuple[np.ndarray, np.ndarray]:
    """Scale-free features for target day t = o + h - 1 given y[:o], for one series.

    Returns (X, scale). All indices used are < o.
    """
    o = origins
    t = o + h - 1
    csum = np.concatenate([[0.0], np.cumsum(y)])

    def window_mean(lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
        lo = np.maximum(lo, 0)
        n = np.maximum(hi - lo, 1)
        return (csum[hi] - csum[lo]) / n

    scale = window_mean(o - 28, o) + 1.0
    m7 = window_mean(o - 7, o) / scale
    m91 = window_mean(o - 91, o) / scale
    k0 = int(np.ceil(h / 7))
    lags = np.stack([y[t - 7 * k] for k in range(k0, k0 + 4)], axis=1)
    same_dow_mean = lags.mean(axis=1) / scale
    same_dow_last = lags[:, 0] / scale
    has_ly = (o - LAST_YEAR - 28 >= 0).astype(float)
    ly_num = window_mean(t - LAST_YEAR - 14, t - LAST_YEAR + 14)
    ly_den = window_mean(o - LAST_YEAR - 28, o - LAST_YEAR)
    ok = (has_ly > 0) & (ly_den > 1.0)
    ly_ratio = np.where(ok, ly_num / np.where(ok, ly_den, 1.0), 1.0)
    ly_ratio = np.clip(ly_ratio, 0.2, 5.0)
    has_ly = ok.astype(float)
    # weekday as position mod 7: fit and predict always index the same panel from day 0
    dow = np.zeros((len(o), 7))
    dow[np.arange(len(o)), t % 7] = 1.0
    x = np.column_stack(
        [
            m7,
            m91,
            same_dow_mean,
            same_dow_last,
            has_ly,
            ly_ratio - 1.0,
            (ly_ratio - 1.0) * m7,
            np.full(len(o), h / horizon),
            dow,
        ]
    )
    return x, scale


class RidgeDirect:
    """Per-series ridge regression on scale-free lag features, one model for all horizons."""

    name = "ridge"

    def __init__(self, alpha: float = 1.0, min_history: int = 91):
        self.alpha = alpha
        self.min_history = min_history

    def _origins(self, n_days: int, horizon: int) -> np.ndarray:
        last = n_days - horizon  # every target t = o + h - 1 <= n_days - 1
        full = LAST_YEAR + 28
        first = full if last - full >= 56 else self.min_history
        if last < first:
            raise ValueError(
                f"need at least {first + horizon} days of training history, got {n_days}"
            )
        return np.arange(first, last + 1)

    def fit(self, y: np.ndarray, horizon: int) -> "RidgeDirect":
        """y: (n_days, n_series) training data only."""
        self.horizon = horizon
        n_days, n_series = y.shape
        origins = self._origins(n_days, horizon)
        self.models_ = []
        residuals = np.zeros((len(origins), n_series))
        for j in range(n_series):
            xs, ts = [], []
            for h in range(1, horizon + 1):
                x, scale = _features(y[:, j], origins, h, horizon)
                xs.append(x)
                ts.append(y[origins + h - 1, j] / scale)
            model = Ridge(alpha=self.alpha).fit(np.vstack(xs), np.concatenate(ts))
            self.models_.append(model)
            # one-step-ahead in-sample residuals, used to estimate the MinT covariance
            x1, s1 = _features(y[:, j], origins, 1, horizon)
            fitted = np.clip(model.predict(x1) * s1, 0.0, None)
            residuals[:, j] = y[origins, j] - fitted
        self.residuals_ = residuals
        return self

    def predict(self, history: np.ndarray, horizon: int) -> np.ndarray:
        if horizon > self.horizon:
            raise ValueError(f"model was fitted for horizon {self.horizon}")
        o = history.shape[0]
        if o < self.min_history:
            raise ValueError(f"need at least {self.min_history} days of history")
        out = np.zeros((horizon, history.shape[1]))
        origin = np.array([o])
        for j, model in enumerate(self.models_):
            for h in range(1, horizon + 1):
                x, scale = _features(history[:, j], origin, h, self.horizon)
                out[h - 1, j] = max(model.predict(x)[0] * scale[0], 0.0)
        return out


def make_base(name: str):
    if name == "snaive":
        return SeasonalNaive()
    if name == "ridge":
        return RidgeDirect()
    raise ValueError(f"unknown base model {name!r} (use snaive or ridge)")
