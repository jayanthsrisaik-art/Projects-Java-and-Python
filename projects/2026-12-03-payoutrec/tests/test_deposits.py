from payoutrec.bizdays import Calendar
from payoutrec.match import Result, match_deposits
from conftest import CFG

P1 = "po_AAAAAAAAAAAAAA"
P2 = "po_BBBBBBBBBBBBBB"
P3 = "po_CCCCCCCCCCCCCC"


def payout(pid, amount, arrival):
    return {"payout_id": pid, "amount_cents": amount, "created_on": arrival, "arrival_date": arrival}


def line(lid, posted, amount, desc="STRIPE TRANSFER"):
    return {"line_id": lid, "posted_on": posted, "amount_cents": amount, "description": desc}


def run(conn, cfg=CFG):
    res = Result()
    match_deposits(conn, cfg, Calendar(), res)
    return res, {(t, k) for t, k, _, _ in res.exceptions}, {(p, l) for p, l, _ in res.deposit_links}


def test_reference_wins_and_short_credit_is_flagged(build):
    conn = build(payouts=[payout(P1, 10000, "2026-09-02")],
                 bank=[line("B1", "2026-09-10", 8500, f"STRIPE TRANSFER ID:{P1}")])
    res, exc, links = run(conn)
    assert links == {(P1, "B1")}  # outside the window, but the reference is authoritative
    assert exc == {("deposit_amount_mismatch", P1)}


def test_late_posting_and_decoys(build):
    # Friday arrival, Labor Day Monday, posted Tuesday = 1 business day late.
    # A same-amount, same-day credit from someone else must not be taken.
    conn = build(payouts=[payout(P1, 10000, "2026-09-04")],
                 bank=[line("D1", "2026-09-04", 10000, "ACH CREDIT INSURANCE CLAIM"),
                       line("B1", "2026-09-08", 10000)])
    res, exc, links = run(conn)
    assert links == {(P1, "B1")} and exc == set()


def test_assignment_prefers_closest_dates(build):
    # Equal amounts on consecutive days: each payout takes the credit from its own
    # day; the earlier payout does not consume the later credit.
    conn = build(payouts=[payout(P1, 5000, "2026-09-02"), payout(P2, 5000, "2026-09-03")],
                 bank=[line("B1", "2026-09-02", 5000), line("B2", "2026-09-03", 5000)])
    _, exc, links = run(conn)
    assert links == {(P1, "B1"), (P2, "B2")} and exc == set()


def test_truncated_reference_disambiguates(build):
    conn = build(payouts=[payout(P1, 5000, "2026-09-02"), payout(P2, 5000, "2026-09-02")],
                 bank=[line("B1", "2026-09-02", 5000, "STRIPE TRNSFR po_BBBBB"),
                       line("B2", "2026-09-02", 5000, "STRIPE TRNSFR po_AAAAA")])
    _, exc, links = run(conn)
    assert links == {(P1, "B2"), (P2, "B1")} and exc == set()


def test_true_tie_is_reported_not_guessed(build):
    conn = build(payouts=[payout(P1, 5000, "2026-09-02"), payout(P2, 5000, "2026-09-02"),
                          payout(P3, 7000, "2026-09-02")],
                 bank=[line("B1", "2026-09-02", 5000), line("B2", "2026-09-02", 5000),
                       line("B3", "2026-09-02", 7000)])
    res, exc, links = run(conn)
    assert links == {(P3, "B3")}
    assert exc == {("ambiguous_match", P1), ("ambiguous_match", P2)}
    assert res.payout_status[P1] == "ambiguous"


def test_batched_credit(build):
    conn = build(payouts=[payout(P1, 4000, "2026-09-02"), payout(P2, 6000, "2026-09-03"),
                          payout(P3, 9999, "2026-09-03")],
                 bank=[line("B1", "2026-09-03", 10000), line("B2", "2026-09-03", 9999)])
    _, exc, links = run(conn)
    assert links == {(P1, "B1"), (P2, "B1"), (P3, "B2")} and exc == set()


def test_ambiguous_batch(build):
    conn = build(payouts=[payout(P1, 4000, "2026-09-02"), payout(P2, 6000, "2026-09-02"),
                          payout(P3, 6000, "2026-09-03")],
                 bank=[line("B1", "2026-09-03", 10000)])
    _, exc, links = run(conn)
    assert links == set()
    assert ("ambiguous_batch", "B1") in exc


def test_missing_vs_in_transit_and_unexplained(build):
    conn = build(payouts=[payout(P1, 4000, "2026-09-21"), payout(P2, 6000, "2026-09-28")],
                 bank=[line("B1", "2026-09-22", 777), line("B2", "2026-09-22", 999, "MOBILE DEPOSIT")])
    res, exc, links = run(conn)
    assert res.payout_status == {P1: "missing", P2: "in_transit"}
    assert exc == {("payout_not_deposited", P1), ("unexplained_deposit", "B1")}


def test_duplicate_reference(build):
    conn = build(payouts=[payout(P1, 4000, "2026-09-02")],
                 bank=[line("B1", "2026-09-02", 4000, f"STRIPE ID:{P1}"),
                       line("B2", "2026-09-03", 4000, f"STRIPE ID:{P1}")])
    _, exc, links = run(conn)
    assert links == {(P1, "B1")} and exc == {("duplicate_deposit", "B2")}
