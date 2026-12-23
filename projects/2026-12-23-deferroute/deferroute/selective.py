"""Selective classification: risk-coverage curves and a threshold with a guarantee.

Notation: a ticket is auto-routed when its confidence ``s >= tau``.  The
*selective risk* R(tau) is the misroute rate among auto-routed tickets;
*coverage* is the fraction auto-routed.

``ltt_threshold`` picks the least conservative threshold such that, with
probability at least 1 - delta over the calibration sample, every selected
threshold has R(tau) <= alpha.  It is fixed-sequence testing (Learn-then-Test,
Angelopoulos et al. 2021): candidate thresholds are tested from most to least
conservative with an exact binomial test of H0: R(tau) >= alpha, and the scan
stops at the first non-rejection.  That controls the family-wise error rate at
delta with no multiplicity correction, however many candidates there are.

Candidates are calibration-score quantiles at coverage 30%, 31%, ..., 100%.
They depend only on the confidences, never on labels, so the tests are valid
conditional on the scores (errors are independent given the scores when items
are i.i.d.).  Starting at 30% coverage instead of the very top matters: a
first test on a handful of items cannot reject H0 when a few percent of labels
are wrong anyway, and its failure would end the scan before it starts.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy.stats import beta, binom

# Confidence grid for the naive baseline: 0.999, 0.998, ..., 0.200.
DEFAULT_GRID = np.round(np.arange(999, 199, -1) / 1000.0, 3)


def risk_coverage_curve(conf: np.ndarray, correct: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Coverage and selective risk when accepting the k most confident items, k = 1..n.

    Ties in confidence are accepted together (the curve only has points at the
    end of each tie block) so the curve does not depend on input order.
    """
    conf = np.asarray(conf, dtype=float)
    err = 1.0 - np.asarray(correct, dtype=float)
    if conf.size == 0:
        raise ValueError("empty input")
    order = np.argsort(-conf, kind="mergesort")
    c, e = conf[order], err[order]
    cum_err = np.cumsum(e)
    k = np.arange(1, len(c) + 1)
    last_of_tie = np.r_[c[1:] != c[:-1], True]
    return k[last_of_tie] / len(c), cum_err[last_of_tie] / k[last_of_tie]


def aurc(conf: np.ndarray, correct: np.ndarray) -> float:
    """Area under the risk-coverage curve (lower is better), step-integrated."""
    cov, risk = risk_coverage_curve(conf, correct)
    widths = np.diff(np.r_[0.0, cov])
    return float(np.sum(widths * risk))


def clopper_pearson_upper(errors: int, n: int, delta: float) -> float:
    """One-sided (1 - delta) upper confidence bound on a binomial proportion."""
    if n == 0:
        return 1.0
    if errors >= n:
        return 1.0
    return float(beta.ppf(1 - delta, errors + 1, n - errors))


def binom_pvalue(errors: int, n: int, alpha: float) -> float:
    """Exact p-value for H0: risk >= alpha against risk < alpha."""
    if n == 0:
        return 1.0
    return float(binom.cdf(errors, n, alpha))


@dataclass(frozen=True)
class ThresholdChoice:
    tau: float | None          # None: no threshold passed, route nothing automatically
    n_selected: int
    errors: int
    coverage: float
    empirical_risk: float
    risk_upper_bound: float
    tested: int                # how many grid points were tested before stopping


def _stats(conf, err, tau):
    sel = conf >= tau
    n = int(sel.sum())
    k = int(err[sel].sum())
    return n, k


DEFAULT_COVERAGES = np.round(np.arange(30, 101) / 100.0, 2)


def min_selected(alpha: float, delta: float) -> int:
    """Smallest n for which zero errors in n rejects H0: risk >= alpha at level delta."""
    return math.ceil(math.log(delta) / math.log(1 - alpha))


def candidate_thresholds(conf, coverages=DEFAULT_COVERAGES) -> list[float]:
    """Label-free candidates: the score that admits each target coverage, most conservative first."""
    conf = np.sort(np.asarray(conf, dtype=float))[::-1]
    covs = np.asarray(coverages, dtype=float)
    if np.any(np.diff(covs) <= 0) or covs.min() <= 0 or covs.max() > 1:
        raise ValueError("coverages must be strictly increasing within (0, 1]")
    taus: list[float] = []
    for c in covs:
        tau = float(conf[max(math.ceil(c * len(conf)), 1) - 1])
        if not taus or tau < taus[-1]:
            taus.append(tau)
    return taus


def ltt_threshold(conf, correct, alpha: float, delta: float, coverages=DEFAULT_COVERAGES) -> ThresholdChoice:
    conf = np.asarray(conf, dtype=float)
    err = 1 - np.asarray(correct, dtype=int)
    if not (0 < alpha < 1 and 0 < delta < 1):
        raise ValueError("alpha and delta must be in (0, 1)")
    chosen = None
    tested = 0
    n_min = min_selected(alpha, delta)
    for tau in candidate_thresholds(conf, coverages):
        n, k = _stats(conf, err, tau)
        if n < n_min:
            continue  # cannot reject even with zero errors; label-free skip
        tested += 1
        if binom_pvalue(k, n, alpha) <= delta:
            chosen = tau
        else:
            break
    return _choice(conf, err, chosen, delta, tested)


def naive_threshold(conf, correct, alpha: float, delta: float = 0.1, grid=DEFAULT_GRID) -> ThresholdChoice:
    """Lowest grid threshold whose *empirical* calibration risk is <= alpha (no guarantee)."""
    conf = np.asarray(conf, dtype=float)
    err = 1 - np.asarray(correct, dtype=int)
    chosen = None
    for tau in np.asarray(grid, dtype=float):
        n, k = _stats(conf, err, tau)
        if n > 0 and k / n <= alpha:
            chosen = float(tau)
    return _choice(conf, err, chosen, delta, len(grid))


def _choice(conf, err, tau, delta, tested) -> ThresholdChoice:
    if tau is None:
        return ThresholdChoice(None, 0, 0, 0.0, 0.0, 1.0, tested)
    n, k = _stats(conf, err, tau)
    return ThresholdChoice(
        tau=tau,
        n_selected=n,
        errors=k,
        coverage=n / len(conf),
        empirical_risk=k / n if n else 0.0,
        risk_upper_bound=clopper_pearson_upper(k, n, delta),
        tested=tested,
    )


def apply_threshold(conf, correct, tau: float | None) -> dict:
    conf = np.asarray(conf, dtype=float)
    correct = np.asarray(correct, dtype=int)
    if tau is None:
        return {"coverage": 0.0, "n_selected": 0, "errors": 0, "selective_risk": None}
    sel = conf >= tau
    n = int(sel.sum())
    k = int((1 - correct[sel]).sum())
    return {"coverage": n / len(conf), "n_selected": n, "errors": k, "selective_risk": (k / n) if n else None}
