"""Points-based scorecard: monotone WoE bins + logistic regression + reason codes.

Every feature's points are a step function of its bin. Because each feature's WoE is
monotone in the declared direction and the fit keeps only features whose coefficient has the
expected (negative) sign, the score is monotone in every input by construction, not by hope.

Scaling: score = offset + factor * ln(odds of good), factor = PDO / ln 2, chosen so that
`base_score` points correspond to `base_odds` good:bad and every `pdo` points double the odds.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

from monoscore.binning import MonotoneBinner
from monoscore.contract import BY_NAME, FEATURE_NAMES, feature_frame

SCHEMA_VERSION = 1


@dataclass
class Scorecard:
    max_bins: int = 10
    min_bin_frac: float = 0.05
    min_iv: float = 0.02
    C: float = 1.0
    base_score: float = 600.0
    base_odds: float = 50.0
    pdo: float = 20.0
    approval_rate: float = 0.70
    binners: dict[str, MonotoneBinner] = field(default_factory=dict)
    features: list[str] = field(default_factory=list)
    coef: dict[str, float] = field(default_factory=dict)
    intercept: float = 0.0
    cutoff: float = 0.0
    dropped: dict[str, str] = field(default_factory=dict)

    @property
    def factor(self) -> float:
        return self.pdo / np.log(2.0)

    @property
    def offset(self) -> float:
        return self.base_score - self.factor * np.log(self.base_odds)

    # -- fitting -------------------------------------------------------------------------
    def fit(self, df: pd.DataFrame, y) -> "Scorecard":
        X = feature_frame(df)
        y = np.asarray(y, int)
        self.binners, self.dropped = {}, {}
        for name in FEATURE_NAMES:
            b = MonotoneBinner(name, BY_NAME[name].direction, self.max_bins, self.min_bin_frac)
            self.binners[name] = b.fit(X[name].to_numpy(), y)
        candidates = []
        for name, b in self.binners.items():
            if b.iv < self.min_iv:
                self.dropped[name] = f"information value {b.iv:.4f} < {self.min_iv}"
            elif len(b.woe) < 2 and b.missing_policy != "own_bin":
                self.dropped[name] = "a single bin carries no information"
            else:
                candidates.append(name)
        # Refit until every coefficient on WoE is negative (higher WoE = safer = lower PD).
        # A positive coefficient means collinearity flipped the feature's effect, which would
        # break monotonicity and make its reason codes nonsensical, so it is removed.
        while candidates:
            W = self._woe_matrix(X, candidates)
            lr = LogisticRegression(C=self.C, max_iter=2000).fit(W, y)
            coefs = lr.coef_[0]
            wrong = [(c, n) for c, n in zip(coefs, candidates) if c >= 0]
            if not wrong:
                break
            c, n = max(wrong)
            self.dropped[n] = f"coefficient sign flipped in the joint fit ({c:+.3f})"
            candidates.remove(n)
        if not candidates:
            raise ValueError("no feature survived selection")
        self.features = candidates
        self.coef = {n: float(c) for n, c in zip(candidates, coefs)}
        self.intercept = float(lr.intercept_[0])
        s = self.score(X)
        self.cutoff = float(np.quantile(s, 1.0 - self.approval_rate))
        return self

    def _woe_matrix(self, X: pd.DataFrame, names) -> np.ndarray:
        return np.column_stack([self.binners[n].transform(X[n].to_numpy()) for n in names])

    # -- points --------------------------------------------------------------------------
    def _points_from_woe(self, name: str, woe) -> np.ndarray:
        share = (self.offset - self.factor * self.intercept) / len(self.features)
        return share - self.factor * self.coef[name] * np.asarray(woe, float)

    def points(self, df: pd.DataFrame) -> pd.DataFrame:
        X = feature_frame(df)
        return pd.DataFrame(
            {n: self._points_from_woe(n, self.binners[n].transform(X[n].to_numpy())) for n in self.features},
            index=df.index,
        )

    def score(self, df: pd.DataFrame) -> np.ndarray:
        return self.points(df).sum(axis=1).to_numpy()

    def predict_pd(self, df: pd.DataFrame) -> np.ndarray:
        log_odds_good = (self.score(df) - self.offset) / self.factor
        return 1.0 / (1.0 + np.exp(log_odds_good))

    def max_points(self, name: str) -> float:
        b = self.binners[name]
        woes = list(b.woe) + ([b.missing_woe] if b.missing_policy == "own_bin" else [])
        return float(self._points_from_woe(name, np.asarray(woes)).max())

    def points_lost(self, df: pd.DataFrame) -> pd.DataFrame:
        pts = self.points(df)
        return pd.DataFrame({n: self.max_points(n) - pts[n] for n in self.features}, index=df.index)

    def reasons(self, df: pd.DataFrame, k: int = 4, min_loss: float = 0.5) -> list[list[str]]:
        """Top-k features by points lost versus that feature's best bin (ties: contract order)."""
        lost = self.points_lost(df)
        order = list(lost.columns)
        out = []
        for row in lost.to_numpy():
            ranked = sorted(range(len(order)), key=lambda j: (-row[j], j))
            out.append([order[j] for j in ranked[:k] if row[j] >= min_loss])
        return out

    # -- reporting -----------------------------------------------------------------------
    def table(self) -> pd.DataFrame:
        rows = []
        for n in self.features:
            b = self.binners[n]
            pts = self._points_from_woe(n, np.asarray(b.woe))
            for lab, w, c, bd, p in zip(b.labels(), b.woe, b.counts, b.bads, pts):
                rows.append(dict(feature=n, bin=lab, count=c, bad_rate=bd / c if c else np.nan, woe=w, points=p))
            mp = float(self._points_from_woe(n, b.missing_woe))
            rows.append(
                dict(
                    feature=n,
                    bin=f"missing ({b.missing_policy})",
                    count=b.missing_count,
                    bad_rate=b.missing_bads / b.missing_count if b.missing_count else np.nan,
                    woe=b.missing_woe,
                    points=mp,
                )
            )
        return pd.DataFrame(rows)

    # -- persistence ---------------------------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "schema_version": SCHEMA_VERSION,
            "params": dict(
                max_bins=self.max_bins,
                min_bin_frac=self.min_bin_frac,
                min_iv=self.min_iv,
                C=self.C,
                base_score=self.base_score,
                base_odds=self.base_odds,
                pdo=self.pdo,
                approval_rate=self.approval_rate,
            ),
            "features": self.features,
            "coef": self.coef,
            "intercept": self.intercept,
            "cutoff": self.cutoff,
            "dropped": self.dropped,
            "binners": {n: b.to_dict() for n, b in self.binners.items()},
        }

    def save(self, path) -> None:
        with open(path, "w") as fh:
            json.dump(_round(self.to_dict()), fh, indent=1)
            fh.write("\n")

    @classmethod
    def from_dict(cls, d: dict) -> "Scorecard":
        if d.get("schema_version") != SCHEMA_VERSION:
            raise ValueError(f"unsupported scorecard schema {d.get('schema_version')!r}")
        sc = cls(**d["params"])
        sc.features = list(d["features"])
        sc.coef = {k: float(v) for k, v in d["coef"].items()}
        sc.intercept = float(d["intercept"])
        sc.cutoff = float(d["cutoff"])
        sc.dropped = dict(d["dropped"])
        sc.binners = {n: MonotoneBinner.from_dict(b) for n, b in d["binners"].items()}
        unknown = [n for n in sc.features if n not in BY_NAME]
        if unknown:
            raise ValueError(f"scorecard uses features outside the contract: {unknown}")
        return sc

    @classmethod
    def load(cls, path) -> "Scorecard":
        with open(path) as fh:
            return cls.from_dict(json.load(fh))


def _round(obj, nd: int = 10):
    """Round floats so saved models are stable text across platforms."""
    if isinstance(obj, float):
        return round(obj, nd)
    if isinstance(obj, dict):
        return {k: _round(v, nd) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_round(v, nd) for v in obj]
    return obj
