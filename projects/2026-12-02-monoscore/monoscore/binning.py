"""Monotone weight-of-evidence binning for one numeric feature.

Algorithm (fit on training rows only):
1. start from up to `max_bins` quantile bins of the non-missing values;
2. while any adjacent pair of bins orders its smoothed bad odds against the declared
   direction (ties count as violations), merge the violating pair whose odds are closest;
3. while a bin holds fewer than `min_bin_frac` of the rows, merge it into the neighbour with
   the closer odds (merging neighbours of a monotone sequence keeps it monotone);
4. WoE_i = ln(good share_i / bad share_i) with +0.5 smoothing, so higher WoE = safer.

Missing values get their own bin when there are enough of them, otherwise the WoE of the
riskiest bin (a conservative default that never rewards an applicant for omitting data).
Values outside the training range fall into the edge bins.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class MonotoneBinner:
    name: str
    direction: int
    max_bins: int = 10
    min_bin_frac: float = 0.05
    cuts: list[float] = field(default_factory=list)  # bin i covers (cuts[i-1], cuts[i]]
    woe: list[float] = field(default_factory=list)
    counts: list[int] = field(default_factory=list)
    bads: list[int] = field(default_factory=list)
    missing_woe: float = 0.0
    missing_count: int = 0
    missing_bads: int = 0
    missing_policy: str = "riskiest_bin"
    iv: float = 0.0

    # -- fitting -------------------------------------------------------------------------
    def fit(self, x, y) -> "MonotoneBinner":
        if self.direction not in (-1, 1):
            raise ValueError("direction must be +1 or -1")
        x = np.asarray(x, float)
        y = np.asarray(y, int)
        if x.shape != y.shape:
            raise ValueError("x and y must have the same length")
        miss = np.isnan(x)
        xv, yv = x[~miss], y[~miss]
        if xv.size == 0:
            raise ValueError(f"{self.name}: no non-missing training values")
        n_total = x.size
        min_count = max(1, int(np.ceil(self.min_bin_frac * n_total)))

        qs = np.quantile(xv, np.linspace(0, 1, self.max_bins + 1)[1:-1], method="lower")
        cuts = [float(c) for c in np.unique(qs)]
        idx = np.searchsorted(cuts, xv, side="left")
        k = len(cuts) + 1
        n = np.bincount(idx, minlength=k).astype(float)
        b = np.bincount(idx, weights=yv, minlength=k).astype(float)

        def odds(nn, bb):
            return (bb + 0.5) / (nn - bb + 0.5)

        def merge(i):  # merge bin i with bin i+1 by deleting the cut between them
            nonlocal n, b, cuts
            n = np.concatenate([n[:i], [n[i] + n[i + 1]], n[i + 2 :]])
            b = np.concatenate([b[:i], [b[i] + b[i + 1]], b[i + 2 :]])
            cuts = cuts[:i] + cuts[i + 1 :]

        while len(n) > 1 and (n == 0).any():  # only the top bin can be empty here
            i = int(np.flatnonzero(n == 0)[0])
            merge(i if i < len(n) - 1 else i - 1)

        while len(n) > 1:
            o = odds(n, b)
            diff = self.direction * (o[1:] - o[:-1])  # must be > 0
            viol = np.flatnonzero(diff <= 0)
            if viol.size == 0:
                break
            merge(int(viol[np.argmin(np.abs(o[viol + 1] - o[viol]))]))

        while len(n) > 1 and n.min() < min_count:
            i = int(np.argmin(n))
            o = odds(n, b)
            if i == 0:
                j = 0
            elif i == len(n) - 1:
                j = i - 1
            else:
                j = i - 1 if abs(o[i] - o[i - 1]) <= abs(o[i + 1] - o[i]) else i
            merge(j)

        good = n - b
        G = float((1 - y).sum())
        B = float(y.sum())
        has_missing_bin = miss.sum() >= min_count
        k = len(n) + (1 if has_missing_bin else 0)
        woe = np.log((good + 0.5) / (G + 0.5 * k)) - np.log((b + 0.5) / (B + 0.5 * k))
        self.cuts = [float(c) for c in cuts]
        self.woe = [float(w) for w in woe]
        self.counts = [int(c) for c in n]
        self.bads = [int(c) for c in b]
        self.missing_count = int(miss.sum())
        self.missing_bads = int(y[miss].sum())
        dist_g = (good + 0.5) / (G + 0.5 * k)
        dist_b = (b + 0.5) / (B + 0.5 * k)
        iv = float(np.sum((dist_g - dist_b) * woe))
        if has_missing_bin:
            mg = self.missing_count - self.missing_bads
            mw = np.log((mg + 0.5) / (G + 0.5 * k)) - np.log((self.missing_bads + 0.5) / (B + 0.5 * k))
            self.missing_woe = float(mw)
            self.missing_policy = "own_bin"
            iv += float(((mg + 0.5) / (G + 0.5 * k) - (self.missing_bads + 0.5) / (B + 0.5 * k)) * mw)
        else:
            self.missing_woe = float(min(self.woe))
            self.missing_policy = "riskiest_bin"
        self.iv = iv
        return self

    # -- applying ------------------------------------------------------------------------
    def bin_index(self, x) -> np.ndarray:
        """Bin number per value; -1 for missing."""
        x = np.asarray(x, float)
        idx = np.searchsorted(np.asarray(self.cuts, float), x, side="left")
        return np.where(np.isnan(x), -1, idx)

    def transform(self, x) -> np.ndarray:
        idx = self.bin_index(x)
        woe = np.asarray(self.woe, float)
        return np.where(idx < 0, self.missing_woe, woe[np.clip(idx, 0, len(woe) - 1)])

    def labels(self) -> list[str]:
        edges = [-np.inf] + self.cuts + [np.inf]
        out = []
        for lo, hi in zip(edges[:-1], edges[1:]):
            lo_s = "-inf" if np.isinf(lo) else f"{lo:g}"
            hi_s = "inf" if np.isinf(hi) else f"{hi:g}"
            out.append(f"({lo_s}, {hi_s}]" if not np.isinf(hi) else f"({lo_s}, inf)")
        return out

    def is_monotone(self) -> bool:
        w = np.asarray(self.woe)
        # higher WoE = safer; direction +1 (riskier when larger) needs WoE strictly decreasing
        return bool(np.all(-self.direction * np.diff(w) > 0))

    # -- persistence ---------------------------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "direction": self.direction,
            "cuts": self.cuts,
            "woe": self.woe,
            "counts": self.counts,
            "bads": self.bads,
            "missing_woe": self.missing_woe,
            "missing_count": self.missing_count,
            "missing_bads": self.missing_bads,
            "missing_policy": self.missing_policy,
            "iv": self.iv,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "MonotoneBinner":
        return cls(
            name=d["name"],
            direction=int(d["direction"]),
            cuts=list(d["cuts"]),
            woe=list(d["woe"]),
            counts=list(d["counts"]),
            bads=list(d["bads"]),
            missing_woe=float(d["missing_woe"]),
            missing_count=int(d["missing_count"]),
            missing_bads=int(d["missing_bads"]),
            missing_policy=d["missing_policy"],
            iv=float(d["iv"]),
        )
