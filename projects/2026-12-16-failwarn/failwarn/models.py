"""Scorers: two rules a maintenance team would actually use, and two learned models.

All scorers share ``fit(X, y)`` and ``score(X) -> np.ndarray`` (higher = riskier) so the alert
policy can treat them identically.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from failwarn.features import FEATURES


class CalendarRule:
    """Time-based maintenance: risk = days since the last repair or service."""

    name = "calendar rule (days since service)"

    def fit(self, X: pd.DataFrame, y: np.ndarray) -> "CalendarRule":
        return self

    def score(self, X: pd.DataFrame) -> np.ndarray:
        return X["days_since_service"].to_numpy(dtype=float)


class VibrationRule:
    """Fleet-wide absolute threshold on 7-day mean vibration."""

    name = "vibration threshold (7d mean)"

    def fit(self, X: pd.DataFrame, y: np.ndarray) -> "VibrationRule":
        return self

    def score(self, X: pd.DataFrame) -> np.ndarray:
        return X["vib_mean_7d"].fillna(0.0).to_numpy(dtype=float)


class LogisticModel:
    name = "logistic regression"

    def __init__(self, features: list[str] | None = None):
        self.features = features or FEATURES
        self.pipe = make_pipeline(
            SimpleImputer(strategy="median"),
            StandardScaler(),
            LogisticRegression(max_iter=2000),
        )

    def fit(self, X: pd.DataFrame, y: np.ndarray) -> "LogisticModel":
        self.pipe.fit(X[self.features], y)
        return self

    def score(self, X: pd.DataFrame) -> np.ndarray:
        return self.pipe.predict_proba(X[self.features])[:, 1]


class GBMModel:
    name = "gradient boosting"

    def __init__(self, features: list[str] | None = None, seed: int = 0):
        self.features = features or FEATURES
        self.clf = HistGradientBoostingClassifier(
            max_iter=300,
            learning_rate=0.05,
            max_leaf_nodes=15,
            min_samples_leaf=50,
            l2_regularization=1.0,
            early_stopping=False,
            random_state=seed,
        )

    def fit(self, X: pd.DataFrame, y: np.ndarray) -> "GBMModel":
        self.clf.fit(X[self.features], y)
        return self

    def score(self, X: pd.DataFrame) -> np.ndarray:
        return self.clf.predict_proba(X[self.features])[:, 1]
