"""Models, baselines, threshold selection and metrics.

Positive class = ``regression`` (a failure caused by the code). A failure
the model scores below the threshold gets the verdict ``rerun`` (likely a
flake); at or above it gets ``investigate``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .features import FEATURES, FailureRow, feature_matrix

MODEL_VERSION = 1


def truth_labels(rows: list[FailureRow], truth: dict[tuple[str, str], str]) -> np.ndarray:
    """1 if the failure was caused by a regression, else 0. Raises on unlabeled rows."""
    out = []
    for r in rows:
        cause = truth.get((r.run_id, r.test_id))
        if cause is None:
            raise KeyError(f"no ground truth for {r.run_id} {r.test_id}")
        out.append(1 if cause == "regression" else 0)
    return np.array(out, dtype=int)


def retry_proxy_labels(rows: list[FailureRow]) -> np.ndarray:
    """The label a team could actually collect: 'regression' iff the retry also failed."""
    return np.array([1 if r.retry_status in ("fail", "error") else 0 for r in rows], dtype=int)


def make_model(kind: str, seed: int = 0):
    if kind == "logreg":
        return make_pipeline(StandardScaler(), LogisticRegression(max_iter=2000))
    if kind == "hgb":
        return HistGradientBoostingClassifier(
            max_iter=300, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=20,
            l2_regularization=1.0, random_state=seed,
        )
    raise ValueError(f"unknown model kind {kind!r}")


def fit(kind: str, rows: list[FailureRow], y: np.ndarray, seed: int = 0):
    model = make_model(kind, seed)
    model.fit(np.asarray(feature_matrix(rows)), y)
    return model


def predict_proba(model, rows: list[FailureRow]) -> np.ndarray:
    if not rows:
        return np.zeros(0)
    return model.predict_proba(np.asarray(feature_matrix(rows)))[:, 1]


# --- baselines (scores in [0, 1], higher = more likely regression) ---------

def baseline_rerun_once(rows: list[FailureRow]) -> np.ndarray:
    """Industry default: rerun; a failure that fails again is a regression. Costs a rerun."""
    return retry_proxy_labels(rows).astype(float)


def baseline_known_flaky(rows: list[FailureRow]) -> np.ndarray:
    """Quarantine list: dismiss failures of tests that ever passed on a retry before."""
    return np.array([0.0 if r.evidence["prior_retry_passes"] > 0 else 1.0 for r in rows])


def baseline_fail_rate(rows: list[FailureRow]) -> np.ndarray:
    """Tests that rarely fail are more suspicious when they do (score = 1 - past fail rate)."""
    return np.array([1.0 - r.features["hist_fail_rate"] for r in rows])


def baseline_touches_module(rows: list[FailureRow]) -> np.ndarray:
    """Blame the diff: a failure in a module the commit changed is a regression."""
    return np.array([r.features["touches_module"] for r in rows])


BASELINES = {
    "rerun_once": baseline_rerun_once,
    "known_flaky_list": baseline_known_flaky,
    "fail_rate": baseline_fail_rate,
    "touches_module": baseline_touches_module,
}


# --- thresholds & metrics ---------------------------------------------------

def threshold_for_recall(y: np.ndarray, scores: np.ndarray, target_recall: float) -> float:
    """Largest threshold t with recall(score >= t) >= target_recall on (y, scores)."""
    pos = np.sort(scores[y == 1])[::-1]
    if len(pos) == 0:
        return 0.5
    k = int(np.ceil(target_recall * len(pos))) - 1
    return float(pos[min(max(k, 0), len(pos) - 1)])


def operating_point(y: np.ndarray, scores: np.ndarray, threshold: float) -> dict:
    flagged = scores >= threshold
    tp = int(np.sum(flagged & (y == 1)))
    fp = int(np.sum(flagged & (y == 0)))
    fn = int(np.sum(~flagged & (y == 1)))
    tn = int(np.sum(~flagged & (y == 0)))
    return {
        "threshold": round(float(threshold), 6),
        "regression_recall": round(tp / (tp + fn), 4) if tp + fn else None,
        "investigate_precision": round(tp / (tp + fp), 4) if tp + fp else None,
        "missed_regressions": fn,
        "flakes_sent_to_rerun": round(tn / (tn + fp), 4) if tn + fp else None,
        "flakes_escalated": fp,
        "investigations": tp + fp,
    }


def score_metrics(y: np.ndarray, scores: np.ndarray) -> dict:
    if len(set(y.tolist())) < 2:
        return {"average_precision": None, "roc_auc": None}
    return {
        "average_precision": round(float(average_precision_score(y, scores)), 4),
        "roc_auc": round(float(roc_auc_score(y, scores)), 4),
    }


# --- persistence --------------------------------------------------------------

@dataclass
class TrainedModel:
    model: object
    kind: str
    threshold: float
    target_recall: float
    features: tuple[str, ...] = FEATURES
    version: int = MODEL_VERSION

    def save(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(self.__dict__, path)

    @classmethod
    def load(cls, path: str | Path) -> "TrainedModel":
        d = joblib.load(path)
        if d.get("version") != MODEL_VERSION or tuple(d.get("features", ())) != FEATURES:
            raise ValueError("model file was trained with a different feature set; retrain")
        return cls(**d)


def train_with_threshold(kind, train_rows, y_train, val_rows, y_val, target_recall=0.95, seed=0):
    model = fit(kind, train_rows, y_train, seed)
    thr = threshold_for_recall(y_val, predict_proba(model, val_rows), target_recall)
    return TrainedModel(model=model, kind=kind, threshold=thr, target_recall=target_recall)


# --- human-readable reasons -------------------------------------------------

def reasons(row: FailureRow) -> list[str]:
    """Plain facts that point one way or the other. Facts, not model attributions."""
    e = row.evidence
    out = []
    if e["commit_touches_module"]:
        out.append(f"this commit changed module '{e['module']}'")
    elif e["commits_since_module_change"] <= 3:
        out.append(f"module '{e['module']}' changed {e['commits_since_module_change']} commit(s) ago")
    if e["failed_on_previous_run"]:
        out.append("also failed on the previous commit's run")
    if e["prior_retry_passes"]:
        out.append(f"passed on retry after {e['prior_retry_passes']} earlier failure(s)")
    if e["same_signature_passed_on_retry"]:
        out.append(f"same error seen {e['same_signature_seen']}x before, "
                   f"{e['same_signature_passed_on_retry']}x passed on retry")
    if e["prior_runs"] and not e["prior_failures"]:
        out.append(f"passed all {e['prior_runs']} earlier runs")
    if e["message_kind"] in ("timeout", "network", "resource"):
        out.append(f"error looks like a {e['message_kind']} problem")
    if e["runner_fail_ratio"] >= 2:
        out.append(f"runner {row.runner} is failing {e['runner_fail_ratio']:.1f}x more than usual")
    if e["same_module_failures_in_run"]:
        out.append(f"{e['same_module_failures_in_run']} other test(s) in the same module failed")
    return out


def triage(tm: TrainedModel, rows: list[FailureRow]) -> list[dict]:
    probs = predict_proba(tm.model, rows)
    return [
        {
            "test_id": r.test_id,
            "status": r.status,
            "message": r.message,
            "p_regression": round(float(p), 4),
            "verdict": "investigate" if p >= tm.threshold else "rerun",
            "reasons": reasons(r),
        }
        for r, p in zip(rows, probs)
    ]
