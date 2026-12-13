"""Reproducible evaluation: grouped product split, held-out store, hand-written challenge set."""
from __future__ import annotations

import csv
import json
import random
import statistics
from dataclasses import dataclass
from pathlib import Path

from .assemble import Quantity, same_quantity
from .baseline import baseline_parse
from .model import RoleModel
from .synth import STORES, Listing, generate


@dataclass
class Example:
    title: str
    price: float
    truth: Quantity
    store: str = ""
    note: str = ""


def split_families(listings: list[Listing], seed: int, frac=(0.70, 0.15, 0.15)) -> tuple[set, set, set]:
    """Split by product family (category|brand|product) so no product appears on both sides."""
    fams = sorted({x.family for x in listings})
    random.Random(seed).shuffle(fams)
    a = int(len(fams) * frac[0])
    b = a + int(len(fams) * frac[1])
    return set(fams[:a]), set(fams[a:b]), set(fams[b:])


def to_examples(listings: list[Listing]) -> list[Example]:
    return [Example(x.title, x.price, Quantity(x.dim, x.total), x.store) for x in listings]


def load_challenge(path: Path) -> list[Example]:
    with open(path, newline="", encoding="utf-8") as f:
        return [
            Example(r["title"], float(r["price"]), Quantity(r["true_dim"], float(r["true_total"])), "challenge", r["note"])
            for r in csv.DictReader(f)
        ]


def train(listings: list[Listing], context: bool = True, seed: int = 0) -> RoleModel:
    return RoleModel(context=context, seed=seed).fit([x.title for x in listings], [x.candidate_roles() for x in listings])


def choose_threshold(model: RoleModel, val: list[Example], target: float = 0.99) -> float:
    """Lowest confidence threshold whose accepted validation accuracy reaches ``target``."""
    scored = [(model.parse(e.title), e) for e in val]
    return _pick(scored, target)


def choose_threshold_shifted(store_models: dict[str, RoleModel], val: list[Example], target: float = 0.99) -> float:
    """Pick the threshold on validation listings parsed by a model that never saw their store."""
    scored = [(store_models[e.store].parse(e.title), e) for e in val if e.store in store_models]
    return _pick(scored, target)


def _pick(scored, target: float) -> float:
    for t in THRESHOLDS:
        acc = [same_quantity(p.quantity, e.truth) for p, e in scored if p.confidence >= t]
        if acc and sum(acc) / len(acc) >= target:
            return t
    return THRESHOLDS[-1]


THRESHOLDS = [0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.95, 0.97, 0.99]


def unit_price_error(q: Quantity | None, e: Example) -> float | None:
    """Relative unit-price error, or None when dimensions differ / nothing was parsed."""
    if q is None or q.dim != e.truth.dim or q.total <= 0:
        return None
    return abs(e.truth.total / q.total - 1.0)


def score(name: str, examples: list[Example], predict, threshold: float | None = None) -> dict:
    n = len(examples)
    correct = accepted = accepted_wrong = no_parse = wrong_dim = 0
    errs = []
    for e in examples:
        out = predict(e.title)
        q, conf = (out.quantity, out.confidence) if hasattr(out, "quantity") else (out, 1.0)
        ok = same_quantity(q, e.truth)
        correct += ok
        no_parse += q is None
        wrong_dim += q is not None and q.dim != e.truth.dim
        err = unit_price_error(q, e)
        if not ok and err is not None:
            errs.append(err)
        if threshold is not None and q is not None and conf >= threshold:
            accepted += 1
            accepted_wrong += not ok
    res = {
        "method": name,
        "n": n,
        "accuracy": round(correct / n, 4),
        "no_parse": no_parse,
        "wrong_dimension": wrong_dim,
        "median_unit_price_error_when_wrong": round(statistics.median(errs), 4) if errs else None,
    }
    if threshold is not None:
        res |= {
            "threshold": threshold,
            "coverage": round(accepted / n, 4),
            "accepted_accuracy": round((accepted - accepted_wrong) / accepted, 4) if accepted else None,
            "silent_error_rate": round(accepted_wrong / n, 4),
        }
    else:
        # a rule system accepts everything it can parse
        res |= {"coverage": round((n - no_parse) / n, 4), "silent_error_rate": round((n - correct - no_parse) / n, 4)}
    return res


def threshold_curve(model: RoleModel, examples: list[Example]) -> list[dict]:
    """Coverage and accepted accuracy at every threshold on the grid."""
    scored = [(model.parse(e.title), e) for e in examples]
    out = []
    for t in THRESHOLDS:
        acc = [same_quantity(p.quantity, e.truth) for p, e in scored if p.quantity is not None and p.confidence >= t]
        out.append({"threshold": t, "coverage": round(len(acc) / len(examples), 4),
                    "accepted_accuracy": round(sum(acc) / len(acc), 4) if acc else None})
    return out


def challenge_row(e: Example, model: RoleModel) -> dict:
    p = model.parse(e.title)
    b = baseline_parse(e.title)
    return {
        "title": e.title, "note": e.note,
        "truth": f"{e.truth.dim} {e.truth.total:.1f}",
        "baseline": f"{b.dim} {b.total:.1f}" if b else "-",
        "baseline_ok": same_quantity(b, e.truth),
        "model": f"{p.quantity.dim} {p.quantity.total:.1f}" if p.quantity else "-",
        "model_ok": same_quantity(p.quantity, e.truth),
        "confidence": round(p.confidence, 3),
        "review": p.quantity is None or p.confidence < model.threshold,
    }


def run(n: int = 8000, seed: int = 7, challenge: Path | None = None, dev: Path | None = None, verbose: bool = True) -> dict:
    data = generate(n, seed=seed)
    tr_f, va_f, te_f = split_families(data, seed)
    train_l = [x for x in data if x.family in tr_f]
    val = to_examples([x for x in data if x.family in va_f])
    test = to_examples([x for x in data if x.family in te_f])
    assert not (tr_f & te_f) and not (tr_f & va_f)

    # Store-held-out models: used for the unseen-store experiment and to set the review
    # threshold under format shift (in-distribution validation is too easy to calibrate on).
    store_models = {s: train([x for x in train_l if x.store != s], context=True, seed=seed) for s in STORES}
    full = train(train_l, context=True, seed=seed)
    full.threshold = choose_threshold_shifted(store_models, val)
    unit_only = train(train_l, context=False, seed=seed)
    unit_only.threshold = choose_threshold(unit_only, val)

    results: dict = {
        "config": {"n": n, "seed": seed, "train_listings": len(train_l), "val_listings": len(val), "test_listings": len(test),
                   "families": {"train": len(tr_f), "val": len(va_f), "test": len(te_f)}},
        "unseen_products": [
            score("baseline_rules", test, baseline_parse),
            score("model_unit_only", test, unit_only.parse, unit_only.threshold),
            score("model_full", test, full.parse, full.threshold),
        ],
        "unseen_store": [],
    }
    for s in STORES:
        val_s = [e for e in val if e.store != s]
        te_s = [e for e in test if e.store == s]
        m = store_models[s]
        m.threshold = choose_threshold_shifted({k: v for k, v in store_models.items() if k != s}, val_s)
        results["unseen_store"].append({
            "held_out_store": s,
            "baseline_rules": score("baseline_rules", te_s, baseline_parse),
            "model_full": score("model_full", te_s, m.parse, m.threshold),
        })
    for key, path in (("challenge_dev", dev), ("challenge_test", challenge)):
        if path is None:
            continue
        ch = load_challenge(path)
        results[key] = [
            score("baseline_rules", ch, baseline_parse),
            score("model_unit_only", ch, unit_only.parse, unit_only.threshold),
            score("model_full", ch, full.parse, full.threshold),
        ]
        results[key + "_rows"] = [challenge_row(e, full) for e in ch]
        results[key + "_curve"] = threshold_curve(full, ch)
    results["_model"] = full
    if verbose:
        print(json.dumps({k: v for k, v in results.items() if k != "_model" and not k.endswith(("_rows", "_curve"))}, indent=2))
    return results
