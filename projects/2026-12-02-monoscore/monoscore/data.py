"""Synthetic loan applications with a known, monotone, additive data-generating process.

Because the true default logit is known, the benchmark can check two things real data can't:
whether a model's partial dependence goes the right way, and whether its reason codes name
the features that actually cost the applicant.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from monoscore.contract import FEATURE_NAMES

N_MONTHS = 24
TRAIN_MONTHS = 18  # months 1..18 train, 19..24 out-of-time test
BASE_LOGIT = -2.1
DRIFT_LOGIT = 0.15  # macro deterioration in the test window


def _terms(df: pd.DataFrame) -> pd.DataFrame:
    """True per-feature logit contributions (the interaction is split evenly)."""
    inc = df["annual_income"].to_numpy(float)
    dti = df["dti"].to_numpy(float)
    u = df["revolving_utilization"].to_numpy(float)
    dq = df["delinquencies_2y"].to_numpy(float)
    hist = df["credit_history_months"].to_numpy(float)
    inq = df["inquiries_6m"].to_numpy(float)
    loan = df["loan_amount"].to_numpy(float)
    emp = df["employment_years"].to_numpy(float)

    inter = 0.06 * np.maximum(0.0, dti - 25.0) * np.maximum(0.0, u - 0.5)
    hist_term = np.where(
        np.isnan(hist), 0.0, -0.55 * np.log1p(np.minimum(np.nan_to_num(hist), 360.0) / 12.0)
    )
    return pd.DataFrame(
        {
            "annual_income": -0.9 * np.log(np.clip(inc, 15_000, 250_000) / 60_000),
            "dti": 0.035 * (np.minimum(dti, 60) - 20) + 0.05 * np.maximum(0, np.minimum(dti, 60) - 40)
            + inter / 2,
            "revolving_utilization": 0.6 * np.minimum(u, 1.3) + 2.2 * np.maximum(0, np.minimum(u, 1.3) - 0.7)
            + inter / 2,
            "delinquencies_2y": 0.45 * np.minimum(dq, 4),
            "credit_history_months": hist_term,
            "inquiries_6m": 0.16 * np.minimum(inq, 8),
            "loan_amount": 0.3 * np.log(np.clip(loan, 1_000, 60_000) / 10_000),
            "employment_years": -0.045 * np.minimum(emp, 15),
        },
        index=df.index,
    )


# Most favourable value of each true term over the feature's support (used for reason truth).
_BEST = {
    "annual_income": -0.9 * np.log(250_000 / 60_000),
    "dti": 0.035 * (0 - 20),
    "revolving_utilization": 0.0,
    "delinquencies_2y": 0.0,
    "credit_history_months": -0.55 * np.log1p(360 / 12),
    "inquiries_6m": 0.0,
    "loan_amount": 0.3 * np.log(1_000 / 10_000),
    "employment_years": -0.045 * 15,
}


def true_logit(df: pd.DataFrame) -> np.ndarray:
    month = df["application_month"].to_numpy()
    drift = np.where(month > TRAIN_MONTHS, DRIFT_LOGIT, 0.0)
    return BASE_LOGIT + drift + _terms(df).sum(axis=1).to_numpy()


def true_penalties(df: pd.DataFrame) -> pd.DataFrame:
    """How much each feature raises the true logit above its best possible value (>= 0)."""
    t = _terms(df)
    return pd.DataFrame({n: t[n] - _BEST[n] for n in FEATURE_NAMES}, index=df.index).clip(lower=0)


def generate(rows: int = 30_000, seed: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    month = rng.integers(1, N_MONTHS + 1, size=rows)
    late = month > TRAIN_MONTHS
    inc = np.exp(rng.normal(np.log(58_000), 0.5, rows)) * np.where(late, 1.04, 1.0)
    inc = np.round(np.clip(inc, 12_000, 400_000), -2)
    dti = np.round(np.clip(rng.gamma(4.0, 5.0, rows), 0, 75), 1)
    util = np.clip(rng.beta(2.0, 3.0, rows) * 1.25 + np.where(late, 0.03, 0.0), 0, 1.5).round(3)
    dq = rng.poisson(0.35 + 0.6 * (util > 0.8), rows)
    hist = np.round(rng.gamma(3.0, 40.0, rows)).astype(float)
    hist[rng.random(rows) < 0.07] = np.nan  # thin file: no bureau history at all
    inq = rng.poisson(1.1, rows)
    loan = np.round(np.clip(inc * rng.uniform(0.05, 0.45, rows), 1_000, 80_000), -2)
    emp = np.round(np.clip(rng.exponential(5.0, rows), 0, 40), 1)

    df = pd.DataFrame(
        {
            "application_id": [f"A{seed:02d}{i:06d}" for i in range(rows)],
            "application_month": month,
            "annual_income": inc,
            "dti": dti,
            "revolving_utilization": util,
            "delinquencies_2y": dq,
            "credit_history_months": hist,
            "inquiries_6m": inq,
            "loan_amount": loan,
            "employment_years": emp,
        }
    )
    p = 1.0 / (1.0 + np.exp(-true_logit(df)))
    y = (rng.random(rows) < p).astype(int)
    # Post-origination signal: collections only call borrowers who are already struggling.
    df["collections_calls_90d"] = rng.poisson(0.2 + 2.5 * y)
    df["default_12m"] = y
    return df.sort_values(["application_month", "application_id"]).reset_index(drop=True)


def time_split(df: pd.DataFrame, train_months: int = TRAIN_MONTHS):
    """Out-of-time split: everything up to `train_months` trains, the rest tests."""
    m = df["application_month"]
    return df[m <= train_months].copy(), df[m > train_months].copy()
