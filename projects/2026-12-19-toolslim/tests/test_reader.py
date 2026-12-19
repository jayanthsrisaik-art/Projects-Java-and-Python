import json
import random

from eval.datasets import make_orders
from toolslim.compact import head, head_noted, slim, truncate
from toolslim.reader import NOT_FOUND, answer, grade

OBJ = make_orders(random.Random(11), 200)
RECS = OBJ["data"]["orders"]


def probe(kind, **kw):
    return {"kind": kind, "id_field": "order_id", **kw}


def test_full_payload_answers_everything():
    text = json.dumps(OBJ)
    last = RECS[-1]
    assert answer(text, probe("lookup", id=last["order_id"], field="status")) == last["status"]
    assert answer(text, probe("count", filter={"status": "paid"})) == sum(r["status"] == "paid" for r in RECS)
    assert answer(text, probe("lookup", id="ORD-0", field="status")) == NOT_FOUND


def test_silent_head_gives_confident_wrong_count_noted_head_abstains():
    p = probe("count", filter={"status": "paid"})
    gold = sum(r["status"] == "paid" for r in RECS)
    assert grade(answer(head(OBJ, "", 600), p), gold) == "wrong"
    assert answer(head_noted(OBJ, "", 600), p) is None


def test_truncated_text_only_supports_direct_lookups():
    text = truncate(OBJ, "", 600)
    first = RECS[0]
    assert answer(text, probe("lookup", id=first["order_id"], field="customer")) == first["customer"]
    assert answer(text, probe("lookup", id=RECS[-1]["order_id"], field="customer")) is None
    assert answer(text, probe("count", filter={})) is None


def test_reader_uses_toolslim_aggregates():
    cust = RECS[5]["customer"]
    q = f"Which order from customer {cust} has the highest amount?"
    text = slim(OBJ, q, 500)
    want = max((r for r in RECS if r["customer"] == cust), key=lambda r: r["amount"])["order_id"]
    assert answer(text, probe("argmax", field="amount", filter={"customer": cust})) == want
    # grouped counts answer single-category questions the match block does not cover
    assert answer(text, probe("count", filter={"channel": "web"})) == sum(r["channel"] == "web" for r in RECS)


def test_reader_abstains_when_filter_is_not_covered():
    text = slim(OBJ, "", 500)
    assert answer(text, probe("count", filter={"customer": RECS[0]["customer"], "status": "paid"})) is None
    assert answer(text, probe("lookup", id=RECS[150]["order_id"], field="status")) is None


def test_grade_tolerance():
    assert grade(10.004, 10.0) == "correct"
    assert grade(10.1, 10.0) == "wrong"
    assert grade(None, 3) == "abstain"
