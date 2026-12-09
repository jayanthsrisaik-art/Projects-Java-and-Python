"""Scale-free accuracy metrics. Scales come from the training period only."""

from __future__ import annotations

import numpy as np


def seasonal_scale(train: np.ndarray, season: int = 7) -> np.ndarray:
    """Mean squared seasonal-naive one-step error on the training data, per series.

    Leading all-zero days (a store that had not opened yet) are excluded so a late opener
    is scaled by its trading period.
    """
    train = np.asarray(train, dtype=float)
    out = np.empty(train.shape[1])
    for j in range(train.shape[1]):
        y = train[:, j]
        nz = np.flatnonzero(y)
        start = nz[0] if len(nz) else 0
        y = y[start:]
        if len(y) <= season:
            raise ValueError("series too short to compute a seasonal scale")
        out[j] = np.mean((y[season:] - y[:-season]) ** 2)
    if np.any(out <= 0):
        raise ValueError("a series has zero seasonal variation in training; RMSSE undefined")
    return out


def rmsse(actual: np.ndarray, forecast: np.ndarray, scale: np.ndarray) -> np.ndarray:
    """Root mean squared scaled error per series. actual/forecast: (n_points, n_series)."""
    mse = np.mean((np.asarray(actual) - np.asarray(forecast)) ** 2, axis=0)
    return np.sqrt(mse / scale)


def wape(actual: np.ndarray, forecast: np.ndarray) -> np.ndarray:
    """Weighted absolute percentage error per series (sum |e| / sum actual)."""
    actual = np.asarray(actual, dtype=float)
    denom = np.abs(actual).sum(axis=0)
    return np.abs(actual - forecast).sum(axis=0) / np.where(denom > 0, denom, np.nan)
