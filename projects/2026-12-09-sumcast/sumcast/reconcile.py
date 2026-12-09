"""Forecast reconciliation: turn incoherent base forecasts into ones that add up.

Linear methods all have the form  y_tilde = S @ G @ y_hat,  where S is the summing matrix.
Projection methods use G = (S' W^-1 S)^-1 S' W^-1 for some error covariance W:

* ols          W = I
* wls_struct   W = diag(S @ 1)          (number of stores under each node)
* wls_var      W = diag(residual variances)
* mint_shrink  W = shrunk residual covariance (Schaefer-Strimmer, as in Wickramasuriya et al. 2019)
* mint_sample  W = sample residual covariance (no shrinkage)

Non-projection methods:

* bottom_up    G = [0 | I]                  (keep store forecasts, add them up)
* top_down     G = p e_1'                   (split the total by average historical proportions)
"""

from __future__ import annotations

import numpy as np

from .hierarchy import Hierarchy

METHODS = ("base", "bottom_up", "top_down", "ols", "wls_struct", "wls_var", "mint_shrink", "mint_sample")


def shrink_covariance(residuals: np.ndarray) -> tuple[np.ndarray, float]:
    """Shrink the sample covariance towards its diagonal.

    Follows the estimator used by the hts/fable MinT implementations: residuals are not
    demeaned, lambda is the Schaefer-Strimmer optimal intensity for the correlation matrix.
    Returns (W, lambda).
    """
    x = np.asarray(residuals, dtype=float)
    n, m = x.shape
    if n < 3:
        raise ValueError("need at least 3 residual rows to estimate a covariance")
    cov = x.T @ x / n
    sd = np.sqrt(np.diag(cov))
    if np.any(sd <= 0):
        raise ValueError("a series has zero residual variance; drop it or use wls_struct")
    xs = x / sd
    corr = cov / np.outer(sd, sd)
    v = (1.0 / (n * (n - 1.0))) * ((xs**2).T @ (xs**2) - (1.0 / n) * (xs.T @ xs) ** 2)
    np.fill_diagonal(v, 0.0)
    d = corr.copy()
    np.fill_diagonal(d, 0.0)
    denom = float((d**2).sum())
    lam = 1.0 if denom == 0 else float(np.clip(v.sum() / denom, 0.0, 1.0))
    w = lam * np.diag(np.diag(cov)) + (1.0 - lam) * cov
    return w, lam


def projection_matrix(s: np.ndarray, w: np.ndarray) -> np.ndarray:
    """G = (S' W^-1 S)^-1 S' W^-1, computed with solves instead of explicit inverses."""
    winv_s = np.linalg.solve(w, s)  # W^-1 S
    a = s.T @ winv_s  # S' W^-1 S
    return np.linalg.solve(a, winv_s.T)  # (S'W^-1S)^-1 S'W^-1  (W symmetric)


def historical_proportions(bottom_history: np.ndarray) -> np.ndarray:
    """Gross-Sohl method A: average over days of each store's share of the total."""
    total = bottom_history.sum(axis=1)
    keep = total > 0
    if not keep.any():
        raise ValueError("total is zero over the whole history")
    shares = bottom_history[keep] / total[keep, None]
    return shares.mean(axis=0)


class Reconciler:
    """Fits G for one method from training-period information only."""

    def __init__(self, hierarchy: Hierarchy, method: str):
        if method not in METHODS:
            raise ValueError(f"unknown method {method!r}; choose from {', '.join(METHODS)}")
        self.hierarchy = hierarchy
        self.method = method
        self.lambda_: float | None = None

    def fit(self, residuals: np.ndarray | None = None, bottom_history: np.ndarray | None = None) -> "Reconciler":
        """residuals: (n_obs, n_nodes) in-sample base-forecast errors (for wls_var / mint_*).
        bottom_history: (n_days, n_bottom) training data (for top_down)."""
        h = self.hierarchy
        s = h.summing_matrix()
        n, m = h.n_nodes, h.n_bottom
        method = self.method
        if method == "base":
            self.g_ = None
        elif method == "bottom_up":
            g = np.zeros((m, n))
            g[:, n - m :] = np.eye(m)
            self.g_ = g
        elif method == "top_down":
            if bottom_history is None:
                raise ValueError("top_down needs the bottom-level history")
            p = historical_proportions(bottom_history)
            g = np.zeros((m, n))
            g[:, 0] = p
            self.g_ = g
        elif method == "ols":
            self.g_ = projection_matrix(s, np.eye(n))
        elif method == "wls_struct":
            self.g_ = projection_matrix(s, np.diag(s.sum(axis=1)))
        else:
            if residuals is None:
                raise ValueError(f"{method} needs in-sample residuals")
            if residuals.shape[1] != n:
                raise ValueError(f"residuals must have {n} columns, got {residuals.shape[1]}")
            if method == "wls_var":
                var = np.mean(residuals**2, axis=0)
                if np.any(var <= 0):
                    raise ValueError("a series has zero residual variance")
                self.g_ = projection_matrix(s, np.diag(var))
            elif method == "mint_shrink":
                w, self.lambda_ = shrink_covariance(residuals)
                self.g_ = projection_matrix(s, w)
            else:  # mint_sample
                w = residuals.T @ residuals / residuals.shape[0]
                rank = np.linalg.matrix_rank(w)
                if rank < n:
                    # e.g. base forecasts that are already coherent: aggregate errors are
                    # exact sums of store errors, so the covariance has rank n_bottom
                    raise np.linalg.LinAlgError(f"sample covariance is singular (rank {rank} < {n})")
                self.g_ = projection_matrix(s, w)
        return self

    def apply(self, base: np.ndarray, nonnegative: bool = False) -> np.ndarray:
        """base: (horizon, n_nodes) -> reconciled (horizon, n_nodes).

        With nonnegative=True, negative store forecasts are set to zero and the hierarchy is
        re-aggregated (keeps coherence; the projection's optimality no longer holds exactly).
        """
        if self.method == "base":
            return base.copy()
        bottom = base @ self.g_.T
        if nonnegative:
            bottom = np.clip(bottom, 0.0, None)
        return self.hierarchy.aggregate(bottom)


def coherence_gap(forecasts: np.ndarray, hierarchy: Hierarchy) -> float:
    """Largest |parent - sum(children)| relative to the parent's mean absolute level."""
    s = hierarchy.summing_matrix()
    m = hierarchy.n_bottom
    implied = forecasts[:, -m:] @ s.T
    gap = np.abs(forecasts - implied)[:, : hierarchy.n_nodes - m]
    level = np.mean(np.abs(forecasts[:, : hierarchy.n_nodes - m]), axis=0) + 1e-9
    return float((gap / level).max())
