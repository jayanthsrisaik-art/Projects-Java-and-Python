"""Salary estimator for jobs that do not disclose pay.

Target: log(annual USD midpoint) of jobs whose disclosed salary is a range or a single figure
("up to" / "from" are bounds, not midpoints, and are not used as targets).
Unit of training: one *job* (deduplicated cluster), never one posting, so a repost cannot sit
in train while its twin sits in test.

Model: Ridge on sparse features (title word 1-2 grams, description terms, location, country,
company size, company one-hot), alpha picked by grouped CV inside the training set.
Interval: split-conformal on log residuals from a calibration slice of the training jobs.
By default the calibration slice is ~20% of *companies* (none of their jobs are fitted), so
the interval also covers the "employer we have never seen" case; `calibrate_on="job"`
calibrates on random jobs instead and is narrower but under-covers new companies.
"""

from __future__ import annotations

import pickle
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import Ridge
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

FEATURES = ["title_norm", "description", "location", "country", "company_size", "company_norm"]
ALPHAS = (0.3, 1.0, 3.0, 10.0)


def jobs_frame(conn: sqlite3.Connection) -> pd.DataFrame:
    df = pd.read_sql_query("SELECT * FROM jobs ORDER BY job_id", conn)
    df["company_size"] = df["company_size"].fillna("unknown")
    df["labeled"] = df["salary_kind"].isin(["range", "single"])
    df["y"] = np.where(df["labeled"], np.log(df["annual_usd_mid"].where(df["labeled"], 1.0)), np.nan)
    return df


def _pipeline(alpha: float, use_company: bool = True) -> Pipeline:
    cats = ["location", "country", "company_size"] + (["company_norm"] if use_company else [])
    pre = ColumnTransformer([
        ("title", TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True), "title_norm"),
        ("desc", TfidfVectorizer(min_df=2, sublinear_tf=True, token_pattern=r"[a-z0-9/+#]+"), "description"),
        ("cat", OneHotEncoder(handle_unknown="ignore"), cats),
    ])
    return Pipeline([("pre", pre), ("ridge", Ridge(alpha=alpha))])


@dataclass
class SalaryModel:
    coverage: float = 0.8
    use_company: bool = True
    calibrate_on: str = "company"  # company | job
    seed: int = 0
    alpha: float = 1.0
    q_lo: float = 0.0
    q_hi: float = 0.0
    n_train: int = 0
    n_calib: int = 0
    cv_mae: dict = field(default_factory=dict)
    pipe: Pipeline | None = None

    def fit(self, df: pd.DataFrame) -> "SalaryModel":
        df = df[df["labeled"]].reset_index(drop=True)
        rng = np.random.default_rng(self.seed)
        if self.calibrate_on == "company":
            comps = np.array(sorted(df["company_norm"].unique()))
            cal_comps = set(rng.choice(comps, size=max(1, int(round(0.2 * len(comps)))), replace=False))
            calib = df["company_norm"].isin(cal_comps).to_numpy()
        else:
            calib = rng.random(len(df)) < 0.2
        fit_df, cal_df = df[~calib], df[calib]
        # alpha by 5-fold CV, folds grouped by company so the choice does not reward memorising employers
        gkf = GroupKFold(n_splits=5)
        for a in ALPHAS:
            errs = []
            for tr, va in gkf.split(fit_df, groups=fit_df["company_norm"]):
                p = _pipeline(a, self.use_company).fit(fit_df.iloc[tr][FEATURES], fit_df.iloc[tr]["y"])
                errs.append(np.mean(np.abs(p.predict(fit_df.iloc[va][FEATURES]) - fit_df.iloc[va]["y"])))
            self.cv_mae[a] = float(np.mean(errs))
        self.alpha = min(self.cv_mae, key=self.cv_mae.get)
        self.pipe = _pipeline(self.alpha, self.use_company).fit(fit_df[FEATURES], fit_df["y"])
        resid = cal_df["y"].to_numpy() - self.pipe.predict(cal_df[FEATURES])
        tail = (1 - self.coverage) / 2
        n = len(resid)
        # finite-sample conformal quantiles
        self.q_lo = float(np.quantile(resid, max(0.0, np.floor(tail * (n + 1)) / n)))
        self.q_hi = float(np.quantile(resid, min(1.0, np.ceil((1 - tail) * (n + 1)) / n)))
        self.n_train, self.n_calib = len(fit_df), n
        return self

    def predict(self, df: pd.DataFrame) -> pd.DataFrame:
        mu = self.pipe.predict(df[FEATURES])
        return pd.DataFrame({
            "p50": np.exp(mu),
            "lo": np.exp(mu + self.q_lo),
            "hi": np.exp(mu + self.q_hi),
        }, index=df.index)

    def save(self, path: str | Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            pickle.dump(self, f)

    @staticmethod
    def load(path: str | Path) -> "SalaryModel":
        with open(path, "rb") as f:
            return pickle.load(f)


class BackoffMedian:
    """Baseline: median salary of (title, country), backing off to title, country, global."""

    def fit(self, df: pd.DataFrame) -> "BackoffMedian":
        d = df[df["labeled"]]
        self.levels = [
            (["title_norm", "country"], d.groupby(["title_norm", "country"])["y"].median().to_dict()),
            (["title_norm"], d.groupby("title_norm")["y"].median().to_dict()),
            (["country"], d.groupby("country")["y"].median().to_dict()),
        ]
        self.global_ = float(d["y"].median())
        return self

    def predict_log(self, df: pd.DataFrame) -> np.ndarray:
        out = []
        for _, row in df.iterrows():
            val = self.global_
            for cols, table in self.levels:
                key = tuple(row[c] for c in cols) if len(cols) > 1 else row[cols[0]]
                if key in table:
                    val = table[key]
                    break
            out.append(val)
        return np.array(out)


def metrics(y_true_log: np.ndarray, y_pred_log: np.ndarray, lo=None, hi=None) -> dict:
    err = y_pred_log - y_true_log
    ape = np.abs(np.exp(err) - 1)
    out = {
        "n": int(len(err)),
        "mdape": round(float(np.median(ape)), 4),
        "mean_abs_log_err": round(float(np.mean(np.abs(err))), 4),
        "within_10pct": round(float(np.mean(ape <= 0.10)), 4),
        "median_bias_pct": round(float(np.exp(np.median(err)) - 1), 4),
    }
    if lo is not None:
        t = np.exp(y_true_log)
        out["coverage"] = round(float(np.mean((t >= lo) & (t <= hi))), 4)
        out["median_width_ratio"] = round(float(np.median(hi / lo)), 4)
    return out
