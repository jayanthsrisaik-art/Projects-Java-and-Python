from payoutrec.match import Result, match_orders
from conftest import CFG, charge


def order(n, cust, amount, created):
    return {"order_id": f"ORD-{n:06d}", "customer_email": cust, "amount_cents": amount,
            "created_at": created}


def run(conn):
    res = Result()
    match_orders(conn, CFG, res)
    return res, {(t, k) for t, k, _, _ in res.exceptions}


def test_reference_formats_and_fallback(build):
    conn = build(
        orders=[order(1, "a@x", 1000, "2026-09-01T10:00:00"),
                order(2, "b@x", 2000, "2026-09-01T10:00:00"),
                order(3, "c@x", 3000, "2026-09-01T10:00:00")],
        txns=[charge("t1", "ord000001", "a@x", 1000, "2026-09-01T10:01:00"),
              charge("t2", "#2", "b@x", 2000, "2026-09-01T10:01:00"),
              charge("t3", "", "c@x", 3000, "2026-09-01T10:05:00")])
    res, exc = run(conn)
    assert exc == set()
    assert sorted(res.order_links) == [("ORD-000001", "t1", "reference"),
                                       ("ORD-000002", "t2", "reference"),
                                       ("ORD-000003", "t3", "customer_time")]


def test_mismatch_duplicate_orphan_and_missing(build):
    conn = build(
        orders=[order(1, "a@x", 1000, "2026-09-01T10:00:00"),
                order(2, "b@x", 2000, "2026-09-01T10:00:00"),
                order(3, "c@x", 3000, "2026-09-01T10:00:00")],
        txns=[charge("t1", "ORD-000001", "a@x", 900, "2026-09-01T10:01:00"),
              charge("t2", "ORD-000002", "b@x", 2000, "2026-09-01T10:01:00"),
              charge("t2b", "ORD-000002", "b@x", 2000, "2026-09-01T10:03:00"),
              charge("t9", "ORD-999999", "z@x", 500, "2026-09-01T10:01:00")])
    res, exc = run(conn)
    assert exc == {("amount_mismatch", "ORD-000001"), ("duplicate_charge", "ORD-000002"),
                   ("charge_without_order", "t9"), ("order_without_charge", "ORD-000003")}
    assert ("ORD-000002", "t2", "reference") in res.order_links


def test_duplicate_when_original_lost_its_reference(build):
    # The retry carries the order id, the original charge does not: the earlier
    # charge must still be the primary one and the retry the duplicate.
    conn = build(
        orders=[order(5, "a@x", 1000, "2026-09-01T10:00:00")],
        txns=[charge("t1", "", "a@x", 1000, "2026-09-01T10:01:00"),
              charge("t2", "ORD-000005", "a@x", 1000, "2026-09-01T10:04:00")])
    res, exc = run(conn)
    assert exc == {("duplicate_charge", "ORD-000005")}
    assert res.order_links == [("ORD-000005", "t1", "customer_time")]


def test_fallback_refuses_to_guess(build):
    conn = build(
        orders=[order(1, "a@x", 1000, "2026-09-01T10:00:00"),
                order(2, "a@x", 1000, "2026-09-01T10:02:00")],
        txns=[charge("t1", "", "a@x", 1000, "2026-09-01T10:05:00")])
    _, exc = run(conn)
    assert ("ambiguous_charge", "t1") in exc


def test_fallback_uses_amount_as_tiebreak_and_window(build):
    conn = build(
        orders=[order(1, "a@x", 1000, "2026-09-01T10:00:00"),
                order(2, "a@x", 2500, "2026-09-01T10:02:00"),
                order(3, "d@x", 700, "2026-09-01T09:00:00")],
        txns=[charge("t1", "", "a@x", 2500, "2026-09-01T10:05:00"),
              charge("t2", "", "d@x", 700, "2026-09-01T09:40:00")])  # 40 min > window
    res, exc = run(conn)
    assert ("ORD-000002", "t1", "customer_time") in res.order_links
    assert ("charge_without_order", "t2") in exc and ("order_without_charge", "ORD-000003") in exc
