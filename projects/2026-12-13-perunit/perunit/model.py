"""Candidate role classifier (multinomial logistic regression) with constrained decoding."""
from __future__ import annotations

import hashlib
import math
import pickle
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from sklearn.feature_extraction import DictVectorizer
from sklearn.linear_model import LogisticRegression

from .assemble import ROLES, Quantity, allowed_roles, assemble
from .candidates import Candidate, extract, tokens

_WORD = re.compile(r"[a-z]{2,}")


def candidate_features(title: str, cands: list[Candidate], context: bool = True) -> list[dict[str, float]]:
    """One feature dict per candidate. ``context=False`` keeps only the unit (ablation)."""
    words = sorted(set(_WORD.findall(title.lower())))
    n = len(cands)
    dims = [c.dim for c in cands]
    feats = []
    for i, c in enumerate(cands):
        f: dict[str, float] = {"bias": 1.0, f"unit={c.unit or '-'}": 1.0, f"dim={c.dim}": 1.0}
        if context:
            left = tokens(title[: c.start])[-3:]
            right = tokens(title[c.end:])[:3]
            left = ["^"] * (3 - len(left)) + left
            right = right + ["$"] * (3 - len(right))
            for k in range(3):
                f[f"L{k + 1}={left[-1 - k]}"] = 1.0
                f[f"R{k + 1}={right[k]}"] = 1.0
            f[f"L1R1={left[-1]}|{right[0]}"] = 1.0
            f[f"unit|R1={c.unit}|{right[0]}"] = 1.0
            f[f"unit|L1={c.unit}|{left[-1]}"] = 1.0
            f[f"logv={round(math.log10(c.value) * 2) if c.value > 0 else -9}"] = 1.0
            f["is_int"] = float(c.value.is_integer())
            f[f"pos={'first' if i == 0 else 'last' if i == n - 1 else 'mid'}"] = 1.0
            f[f"n={min(n, 5)}"] = 1.0
            f["in_paren"] = float(title[: c.start].count("(") > title[: c.start].count(")"))
            f["other_massvol"] = float(any(d in ("mass", "volume") for j, d in enumerate(dims) if j != i))
            f["other_count"] = float(any(d == "count" for j, d in enumerate(dims) if j != i))
            f["dup_value"] = float(any(o.value == c.value for o in cands if o.index != i))
            f[f"rank_massvol={sum(1 for o in cands[:i] if o.dim in ('mass', 'volume'))}"] = 1.0
            for w in words:
                f[f"w={w}"] = 0.5
                if c.unit == "oz":
                    f[f"oz|w={w}"] = 1.0
        feats.append(f)
    return feats


def size_conflict(cands: list[Candidate], roles: list[str], rel_tol: float = 0.03) -> bool:
    """True when the predicted sizes do not describe the same quantity."""
    from .units import FLOZ_PER_OZ_MASS, factor

    totals = []
    for c, r in zip(cands, roles):
        if r == "SIZE_FLOZ":
            totals.append(("volume", c.value * FLOZ_PER_OZ_MASS))
        elif r == "SIZE" and c.dim in ("mass", "volume"):
            totals.append((c.dim, c.value * factor(c.unit)))
    if len(totals) < 2:
        return False
    d0, t0 = totals[0]
    return any(d != d0 or abs(t - t0) > rel_tol * t0 for d, t in totals[1:])


@dataclass
class Parse:
    title: str
    candidates: list[Candidate]
    roles: list[str]
    probs: list[float]
    quantity: Quantity | None
    confidence: float

    def as_dict(self, price: float | None = None) -> dict:
        out = {
            "title": self.title,
            "candidates": [
                {"text": self.title[c.start:c.end], "value": c.value, "unit": c.unit or None, "role": r, "p": round(p, 4)}
                for c, r, p in zip(self.candidates, self.roles, self.probs)
            ],
            "dimension": self.quantity.dim if self.quantity else None,
            "total": round(self.quantity.total, 4) if self.quantity else None,
            "confidence": round(self.confidence, 4),
        }
        if price is not None and self.quantity:
            up, label = self.quantity.unit_price(price)
            out |= {"unit_price": round(up, 4), "unit_price_basis": label}
        return out


class RoleModel:
    def __init__(self, context: bool = True, seed: int = 0) -> None:
        self.context = context
        self.vec = DictVectorizer()
        self.clf = LogisticRegression(max_iter=3000, random_state=seed)
        self.threshold = 0.0  # review threshold on confidence, set on validation data

    def fit(self, titles: list[str], roles: list[list[str]]) -> "RoleModel":
        X, y = [], []
        for t, rs in zip(titles, roles):
            cands = extract(t)
            assert len(cands) == len(rs), t
            X.extend(candidate_features(t, cands, self.context))
            y.extend(rs)
        self.clf.fit(self.vec.fit_transform(X), y)
        return self

    def parse(self, title: str) -> Parse:
        cands = extract(title)
        if not cands:
            return Parse(title, [], [], [], None, 0.0)
        P = self.clf.predict_proba(self.vec.transform(candidate_features(title, cands, self.context)))
        classes = list(self.clf.classes_)
        roles, probs = [], []
        for c, row in zip(cands, P):
            ok = allowed_roles(c)
            masked = np.array([p if cl in ok else 0.0 for cl, p in zip(classes, row)])
            if masked.sum() <= 0:
                roles.append("IGNORE")
                probs.append(1.0)
                continue
            masked /= masked.sum()
            k = int(masked.argmax())
            roles.append(classes[k])
            probs.append(float(masked[k]))
        q = assemble(cands, roles, probs)
        conf = min(probs) if q is not None else 0.0
        if q is not None and size_conflict(cands, roles):
            conf = min(conf, 0.5)  # two "sizes" that are not restatements of each other
        return Parse(title, cands, roles, probs, q, conf)

    def fingerprint(self) -> str:
        return hashlib.sha256(pickle.dumps((self.vec.vocabulary_, self.clf.coef_.round(6).tobytes(), self.threshold))).hexdigest()[:12]

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            pickle.dump(self, f)

    @staticmethod
    def load(path: Path) -> "RoleModel":
        # Only load model files you trained yourself: pickle executes code on load.
        with open(path, "rb") as f:
            m = pickle.load(f)
        if not isinstance(m, RoleModel):
            raise TypeError(f"{path} is not a RoleModel")
        return m


assert set(ROLES) >= {"PACK", "SIZE", "SIZE_FLOZ", "COUNT", "BONUS", "IGNORE"}
