import json

import pytest

from deltaview.changes import ChangeError, parse_lines
from deltaview.spec import parse_spec
from deltaview.synth import SPEC

spec = parse_spec(SPEC)
ORDER = {"order_id": 1, "customer_id": 2, "order_date": "2026-10-01", "status": "placed",
         "sku": "SKU-0001", "amount_cents": 500}


def lines(*objs):
    return [o if isinstance(o, str) else json.dumps(o) for o in objs]


def test_valid_batch_keeps_order_and_skips_blank_lines():
    ch = parse_lines(lines({"table": "orders", "op": "upsert", "row": ORDER}, "",
                           {"table": "orders", "op": "delete", "key": {"order_id": 1}}), spec)
    assert [(c.seq, c.op) for c in ch] == [(1, "upsert"), (3, "delete")]


@pytest.mark.parametrize(
    "obj, msg",
    [
        ("{not json", "invalid JSON"),
        ({"table": "nope", "op": "upsert", "row": ORDER}, "unknown table"),
        ({"table": "orders", "op": "merge", "row": ORDER}, "op must be"),
        ({"table": "orders", "op": "upsert", "row": {**ORDER, "extra": 1}}, "unknown column"),
        ({"table": "orders", "op": "upsert", "row": {k: v for k, v in ORDER.items() if k != "sku"}}, "full row"),
        ({"table": "orders", "op": "upsert", "row": {**ORDER, "amount_cents": "5"}}, "expects INTEGER"),
        ({"table": "orders", "op": "upsert", "row": {**ORDER, "amount_cents": True}}, "expects INTEGER"),
        ({"table": "orders", "op": "upsert", "row": {**ORDER, "order_id": None}}, "cannot be null"),
        ({"table": "orders", "op": "upsert", "row": {**ORDER, "status": 3}}, "expects TEXT"),
        ({"table": "orders", "op": "delete", "key": {"order_id": 1, "sku": "x"}}, "exactly"),
        ({"table": "orders", "op": "delete", "row": ORDER, "when": 1}, "unknown field"),
    ],
)
def test_bad_changes_report_line_numbers(obj, msg):
    with pytest.raises(ChangeError, match=msg) as e:
        parse_lines(lines({"table": "orders", "op": "upsert", "row": ORDER}, obj), spec)
    assert e.value.line == 2


def test_nulls_allowed_in_non_key_columns():
    ch = parse_lines(lines({"table": "orders", "op": "upsert", "row": {**ORDER, "amount_cents": None}}), spec)
    assert ch[0].row["amount_cents"] is None
