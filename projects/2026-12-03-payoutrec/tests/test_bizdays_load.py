from datetime import date

from payoutrec.bizdays import Calendar
from payoutrec.match import normalize_ref
from payoutrec.load import load
from conftest import charge

cal = Calendar()


def test_add_skips_weekend_and_holiday():
    fri = date(2026, 9, 4)  # Monday 2026-09-07 is Labor Day
    assert cal.add(fri, 1) == date(2026, 9, 8)
    assert cal.add(date(2026, 9, 5), 0) == date(2026, 9, 8)  # roll Saturday forward
    assert cal.add(date(2026, 9, 8), -1) == fri


def test_diff_is_signed_business_days():
    assert cal.diff(date(2026, 9, 4), date(2026, 9, 8)) == 1
    assert cal.diff(date(2026, 9, 8), date(2026, 9, 4)) == -1
    assert cal.diff(date(2026, 9, 9), date(2026, 9, 9)) == 0
    assert cal.diff(date(2026, 9, 14), date(2026, 9, 18)) == 4


def test_normalize_ref_formats():
    for ref in ("ORD-000123", "ord000123", "000123", "#123", "order_123", " ORD-123 "):
        assert normalize_ref(ref) == 123, ref
    for ref in ("", "txn_000123", "ORD-12a", "INV-123"):
        assert normalize_ref(ref) is None, ref


def test_loader_rejects_bad_rows_with_line_numbers(build):
    good = charge("t1", "ORD-1", "a@x", 1000, "2026-09-01T10:00:00")
    bad_net = {**charge("t2", "ORD-2", "a@x", 1000, "2026-09-01T10:00:00"), "net_cents": 5}
    bad_type = {**charge("t3", "ORD-3", "a@x", 1000, "2026-09-01T10:00:00"), "type": "payout"}
    dup = charge("t1", "ORD-4", "a@x", 1000, "2026-09-01T10:00:00")
    conn = build(
        orders=[{"order_id": "ORD-1", "customer_email": "A@X", "amount_cents": "1000",
                 "created_at": "2026-09-01T09:59:00"},
                {"order_id": "ORD-2", "customer_email": "a@x", "amount_cents": "10.00",
                 "created_at": "2026-09-01T09:59:00"}],
        txns=[good, bad_net, bad_type, dup],
        bank=[{"line_id": "B1", "posted_on": "2026-13-01", "amount_cents": 5, "description": "x"}])
    rejects = conn.execute("SELECT file, line, reason FROM rejects ORDER BY file, line").fetchall()
    assert [(f, ln) for f, ln, _ in rejects] == [
        ("bank_statement.csv", 2), ("orders.csv", 3),
        ("processor_txns.csv", 3), ("processor_txns.csv", 4), ("processor_txns.csv", 5)]
    assert "duplicate key t1" in rejects[-1][2]
    assert conn.execute("SELECT customer_email FROM orders").fetchone()[0] == "a@x"


def test_load_is_a_full_rebuild(build, tmp_path):
    conn = build(orders=[{"order_id": "ORD-1", "customer_email": "a@x", "amount_cents": 1,
                          "created_at": "2026-09-01T00:00:00"}])
    load(tmp_path / "data", conn)
    assert conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 1
