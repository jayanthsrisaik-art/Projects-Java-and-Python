"""Benchmark models behind one interface: fit(df, y) and predict_pd(df).

All models read features through the contract. Only `LeakyGBM` is allowed to add the
post-origination column, and it exists solely to show what a leaked feature looks like in
the metrics; it is never a candidate for deployment.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from monoscore.contract import FEATURE_NAMES, feature_frame, monotonic_cst
from monoscore.scorecard import Scorecard


class RawLogit:
    """Baseline: median imputation + missing indicators + standardised linear logit."""

    name = "raw_logit"

    def __init__(self, seed: int = 0):
        self.pipe = make_pipeline(
            SimpleImputer(strategy="median", add_indicator=True),
            StandardScaler(),
            LogisticRegression(max_iter=2000),
        )

    def fit(self, df, y):
        self.pipe.fit(feature_frame(df), y)
        return self

    def predict_pd(self, df):
        return self.pipe.predict_proba(feature_frame(df))[:, 1]


class GBM:
    name = "gbm"

    def __init__(self, seed: int = 0, monotone: bool = False):
        self.monotone = monotone
        self.name = "gbm_monotone" if monotone else "gbm"
        self.clf = HistGradientBoostingClassifier(
            learning_rate=0.05,
            max_iter=300,
            max_leaf_nodes=31,
            min_samples_leaf=40,
            l2_regularization=1.0,
            early_stopping=False,
            monotonic_cst=monotonic_cst() if monotone else None,
            random_state=seed,
        )

    def fit(self, df, y):
        self.clf.fit(feature_frame(df), y)
        return self

    def predict_pd(self, df):
        return self.clf.predict_proba(feature_frame(df))[:, 1]


class LeakyGBM:
    """GBM that also sees `collections_calls_90d` — a deliberate leakage demonstration."""

    name = "gbm_leaky"
    leak = "collections_calls_90d"

    def __init__(self, seed: int = 0):
        self.clf = HistGradientBoostingClassifier(
            learning_rate=0.05, max_iter=300, max_leaf_nodes=31, min_samples_leaf=40,
            l2_regularization=1.0, early_stopping=False, random_state=seed,
        )

    def _X(self, df):
        X = feature_frame(df)
        X[self.leak] = pd.to_numeric(df[self.leak]).astype(float).to_numpy()
        return X

    def fit(self, df, y):
        self.clf.fit(self._X(df), y)
        return self

    def predict_pd(self, df):
        return self.clf.predict_proba(self._X(df))[:, 1]


class ScorecardModel:
    name = "scorecard"

    def __init__(self, seed: int = 0, **kw):
        self.sc = Scorecard(**kw)

    def fit(self, df, y):
        self.sc.fit(df, y)
        return self

    def predict_pd(self, df):
        return self.sc.predict_pd(df)


def all_models(seed: int = 0) -> list:
    return [RawLogit(seed), ScorecardModel(seed), GBM(seed), GBM(seed, monotone=True), LeakyGBM(seed)]


def counterfactual_penalties(model, df: pd.DataFrame, best: dict[str, float]) -> pd.DataFrame:
    """Model-agnostic reasons: PD drop if one feature alone moved to its most favourable
    training value. A value that is already at least as good is left unchanged (penalty 0);
    a missing value is replaced by the best value. Used for models without a points table."""
    base = model.predict_pd(df)
    X = feature_frame(df)
    out = {}
    for n, d in zip(FEATURE_NAMES, monotonic_cst()):
        x = X[n].to_numpy()
        worse = np.isnan(x) | (d * (x - best[n]) > 0)
        alt = df.copy()
        alt[n] = np.where(worse, best[n], x)
        out[n] = base - model.predict_pd(alt)
    return pd.DataFrame(out, index=df.index)


def best_values(train: pd.DataFrame) -> dict[str, float]:
    """Most favourable observed value per feature (1st/99th percentile to avoid outliers)."""
    X = feature_frame(train)
    out = {}
    for n, d in zip(FEATURE_NAMES, monotonic_cst()):
        out[n] = float(np.nanquantile(X[n], 0.01 if d > 0 else 0.99))
    return out
