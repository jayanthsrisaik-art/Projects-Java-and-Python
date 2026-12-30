"""Basket selection, metrics, baselines and the reorder classifiers."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .features import ALL_FEATURES, Order


# ---------------------------------------------------------------- metrics ---
def f1(pred: set | frozenset, truth: set | frozenset) -> float:
    if not pred and not truth:
        return 1.0
    tp = len(set(pred) & set(truth))
    if tp == 0:
        return 0.0
    p = tp / len(pred)
    r = tp / len(truth)
    return 2 * p * r / (p + r)


def precision_recall(pred, truth) -> tuple[float, float]:
    tp = len(set(pred) & set(truth))
    return (tp / len(pred) if pred else 0.0, tp / len(truth) if truth else 0.0)


# -------------------------------------------------------------- selection ---
def select_threshold(items, probs, threshold: float) -> list[int]:
    """Items with probability >= threshold; always at least the top item."""
    items = list(items)
    probs = np.asarray(probs, dtype=float)
    if len(items) == 0:
        return []
    chosen = [it for it, p in zip(items, probs) if p >= threshold]
    if not chosen:
        chosen = [items[int(np.argmax(probs))]]
    return sorted(chosen)


def expected_f1_curve(probs, expected_new: float = 0.0) -> np.ndarray:
    """Approximate E[F1] of predicting the top-k items, for k = 1..n.

    With independent Bernoulli labels, E[TP_k] is the sum of the top-k
    probabilities and E[|truth|] is the sum of all candidate probabilities
    plus the expected number of never-bought items in the basket. Using the
    ratio of expectations: E[F1_k] ~= 2 * S_k / (k + S_n + expected_new).
    """
    p = np.sort(np.asarray(probs, dtype=float))[::-1]
    s = np.cumsum(p)
    k = np.arange(1, len(p) + 1)
    return 2 * s / (k + s[-1] + max(0.0, expected_new))


def select_expected_f1(items, probs, expected_new: float = 0.0) -> list[int]:
    items = list(items)
    if not items:
        return []
    probs = np.asarray(probs, dtype=float)
    k = int(np.argmax(expected_f1_curve(probs, expected_new))) + 1
    order = np.argsort(-probs, kind="stable")[:k]
    return sorted(items[i] for i in order)


# -------------------------------------------------------------- baselines ---
def last_basket(history: list[Order]) -> list[int]:
    """Repeat the previous order exactly."""
    return sorted(history[-1].items)


def frequent_top_k(history: list[Order]) -> list[int]:
    """The user's k most bought items, k = median basket size; ties by recency."""
    k = max(1, int(round(float(np.median([len(o.items) for o in history])))))
    count: dict[int, int] = {}
    last: dict[int, int] = {}
    for idx, o in enumerate(history):
        for it in o.items:
            count[it] = count.get(it, 0) + 1
            last[it] = idx
    ranked = sorted(count, key=lambda it: (-count[it], -last[it], it))
    return sorted(ranked[:k])


# ----------------------------------------------------------------- models ---
def make_gbm(seed: int = 0) -> HistGradientBoostingClassifier:
    return HistGradientBoostingClassifier(
        learning_rate=0.06,
        max_iter=300,
        max_leaf_nodes=31,
        min_samples_leaf=40,
        l2_regularization=1.0,
        early_stopping=True,
        validation_fraction=0.15,
        n_iter_no_change=20,
        random_state=seed,
    )


def make_logreg():
    return make_pipeline(
        SimpleImputer(strategy="median", add_indicator=True),
        StandardScaler(),
        LogisticRegression(max_iter=2000),
    )


@dataclass
class ReorderModel:
    """A fitted classifier plus the features it uses and its tuned threshold."""

    estimator: object
    features: list[str]
    threshold: float = 0.5

    def predict_proba(self, df: pd.DataFrame) -> np.ndarray:
        return self.estimator.predict_proba(df[self.features])[:, 1]


def fit_model(train: pd.DataFrame, kind: str = "gbm", features=None, seed: int = 0) -> ReorderModel:
    features = list(features or ALL_FEATURES)
    est = make_gbm(seed) if kind == "gbm" else make_logreg()
    est.fit(train[features], train["label"])
    return ReorderModel(est, features)


def baskets_from_scores(
    df: pd.DataFrame, probs: np.ndarray, method: str, threshold: float = 0.5
) -> dict[tuple[int, int], list[int]]:
    """Turn candidate probabilities into one predicted basket per order."""
    work = df[["user_id", "order_number", "item_id", "u_new_item_rate"]].copy()
    work["p"] = probs
    out = {}
    for key, g in work.groupby(["user_id", "order_number"], sort=False):
        if method == "threshold":
            out[key] = select_threshold(g["item_id"], g["p"], threshold)
        elif method == "expected_f1":
            new = g["u_new_item_rate"].iloc[0]
            out[key] = select_expected_f1(g["item_id"], g["p"], 0.0 if np.isnan(new) else float(new))
        else:
            raise ValueError(f"unknown selection method {method!r}")
    return out


def tune_threshold(df: pd.DataFrame, probs: np.ndarray, truth) -> float:
    """Global threshold that maximises mean F1 on the given (validation) orders."""
    grid = np.round(np.arange(0.05, 0.81, 0.01), 2)
    best_t, best = 0.5, -1.0
    for t in grid:
        baskets = baskets_from_scores(df, probs, "threshold", float(t))
        score = float(np.mean([f1(baskets[k], truth[k]) for k in baskets]))
        if score > best + 1e-12:
            best_t, best = float(t), score
    return best_t
