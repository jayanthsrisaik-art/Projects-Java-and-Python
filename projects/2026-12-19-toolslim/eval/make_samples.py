"""Regenerate samples/ (sample payload, questions, expected compacted outputs).

    python -m eval.make_samples
"""

from __future__ import annotations

import json
import random
from pathlib import Path

from toolslim import STRATEGIES, count_tokens, dumps
from toolslim.reader import answer, grade

from .datasets import make_orders

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples"
BUDGET = 800

QUESTIONS = [
    {"name": "lookup_status", "question": "What is the status of order ORD-31017?",
     "probe": {"kind": "lookup", "id_field": "order_id", "id": "ORD-31017", "field": "status"}},
    {"name": "count_customer_status", "question": "How many delivered orders did Acme Health place?",
     "probe": {"kind": "count", "id_field": "order_id", "filter": {"customer": "Acme Health", "status": "delivered"}}},
    # a customer that is not in the result: toolslim cannot detect the value, so it cannot confirm 0
    {"name": "count_absent_customer", "question": "How many delivered orders did Blue Heron Logistics place?",
     "probe": {"kind": "count", "id_field": "order_id", "filter": {"customer": "Blue Heron Logistics", "status": "delivered"}}},
    {"name": "sum_refunded", "question": "What is the total amount of refunded orders?",
     "probe": {"kind": "sum", "id_field": "order_id", "field": "amount", "filter": {"status": "refunded"}}},
    {"name": "argmax_channel", "question": "Which phone order has the highest amount?",
     "probe": {"kind": "argmax", "id_field": "order_id", "field": "amount", "filter": {"channel": "phone"}}},
    {"name": "note_lookup", "question": "Read me the note on ORD-31090.",
     "probe": {"kind": "lookup", "id_field": "order_id", "id": "ORD-31090", "field": "note"}},
]


def payload() -> dict:
    rng = random.Random("toolslim-sample")
    p = make_orders(rng, 120)
    # make ids predictable for the README: renumber from 31000
    for i, o in enumerate(p["data"]["orders"]):
        o["order_id"] = f"ORD-{31000 + i}"
    return p


def gold(p: dict, probe: dict):
    from .datasets import Probe, _gold

    records = p["data"]["orders"]
    if probe["kind"] == "lookup":
        return next(r[probe["field"]] for r in records if r["order_id"] == probe["id"])
    pr = Probe(probe["kind"], "order_id", None, field=probe.get("field"), filter=probe.get("filter", {}))
    return _gold(records, pr, "order_id")


def build() -> dict[str, str]:
    """Return {relative path: file content} for everything under samples/."""
    p = payload()
    files = {"orders_payload.json": json.dumps(p, indent=1, ensure_ascii=False) + "\n"}
    qs = []
    for q in QUESTIONS:
        probe = dict(q["probe"])
        probe["answer"] = gold(p, probe)
        qs.append({**q, "probe": probe})
    files["questions.json"] = json.dumps(qs, indent=1, ensure_ascii=False) + "\n"
    for q in qs:
        exp = {"question": q["question"], "budget": BUDGET, "full_tokens": count_tokens(dumps(p)),
               "gold": q["probe"]["answer"], "strategies": {}}
        for name in ("head", "head_noted", "toolslim"):
            text = STRATEGIES[name](p, q["question"], BUDGET)
            got = answer(text, q["probe"])
            exp["strategies"][name] = {"tokens": count_tokens(text), "reader_answer": got,
                                       "outcome": grade(got, q["probe"]["answer"])}
            if name == "toolslim":
                exp["strategies"][name]["output"] = json.loads(text)
        files[f"expected/{q['name']}.json"] = json.dumps(exp, indent=1, ensure_ascii=False) + "\n"
    return files


def main() -> None:
    for rel, content in build().items():
        path = SAMPLES / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        print("wrote", path.relative_to(ROOT))


if __name__ == "__main__":
    main()
