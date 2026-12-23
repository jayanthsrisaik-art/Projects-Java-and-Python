"""TF-IDF (word + character n-grams) logistic-regression router."""
from __future__ import annotations

import pickle
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import FeatureUnion, Pipeline

from . import HUMAN


def build_pipeline(seed: int = 0) -> Pipeline:
    features = FeatureUnion([
        ("word", TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True)),
        ("char", TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), min_df=3, sublinear_tf=True)),
    ])
    clf = LogisticRegression(C=4.0, max_iter=2000, random_state=seed)
    return Pipeline([("features", features), ("clf", clf)])


@dataclass
class Router:
    pipeline: Pipeline
    tau: float | None
    alpha: float
    delta: float

    @property
    def classes(self) -> list[str]:
        return list(self.pipeline.classes_)

    def scores(self, texts: list[str]) -> tuple[np.ndarray, np.ndarray]:
        """Return (predicted queue, confidence = max class probability)."""
        proba = self.pipeline.predict_proba(texts)
        idx = proba.argmax(axis=1)
        return np.asarray(self.classes)[idx], proba[np.arange(len(texts)), idx]

    def route(self, rows: list[dict]) -> list[dict]:
        if not rows:
            return []
        texts = [r["text"] for r in rows]
        proba = self.pipeline.predict_proba(texts)
        out = []
        for row, p in zip(rows, proba):
            order = np.argsort(-p)
            conf = float(p[order[0]])
            auto = self.tau is not None and conf >= self.tau
            out.append({
                "id": row.get("id"),
                "decision": "auto" if auto else HUMAN,
                "queue": self.classes[order[0]] if auto else None,
                "suggested_queue": self.classes[order[0]],
                "confidence": round(conf, 4),
                "runner_up": self.classes[order[1]],
            })
        return out

    def save(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("wb") as fh:
            pickle.dump(self, fh)

    @staticmethod
    def load(path: str | Path) -> "Router":
        # Only load model files you produced yourself: pickle executes code.
        with Path(path).open("rb") as fh:
            obj = pickle.load(fh)
        if not isinstance(obj, Router):
            raise TypeError(f"{path} does not contain a Router")
        return obj
