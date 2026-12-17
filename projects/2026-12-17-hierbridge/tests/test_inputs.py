from hierbridge.inputs import POSTING_COLUMNS, parse_postings

from helpers import ch, parse


def reasons(rejects):
    return sorted(r.reason for r in rejects)


def test_row_level_rejects():
    rows = [ch("A"), ch("B", "B"), ch("C", eff="2026-02-30"), ch("D", status="paused"),
            ch("E", "A", status="closed"), ch("F", merged="A"), ch("G", status="closed", merged="G"),
            ch("", "A")]
    ok, rej = parse(rows)
    assert [c.node_id for c in ok] == ["A"]
    assert reasons(rej) == sorted(["self_parent", "bad_effective_date", "bad_status", "parent_on_closed_row",
                                   "merge_on_active_row", "self_merge", "missing_node_id"])


def test_duplicate_change_id_rejected():
    ok, rej = parse([ch("A", cid="x"), ch("B", cid="x")])
    assert [c.node_id for c in ok] == ["A"] and reasons(rej) == ["duplicate_change_id"]


def test_identical_rows_deduplicated():
    ok, rej = parse([ch("A"), ch("A")])
    assert len(ok) == 1 and reasons(rej) == ["duplicate"]


def test_later_recorded_correction_wins_regardless_of_file_order():
    late = ch("T", "RIGHT", eff="2026-03-01", rec="2026-03-09")
    early = ch("T", "WRONG", eff="2026-03-01", rec="2026-03-01")
    for rows in ([early, late], [late, early]):
        ok, rej = parse(rows)
        assert [c.parent_id for c in ok] == ["RIGHT"]
        assert reasons(rej) == ["superseded_by_later_record"]


def test_conflict_with_same_recorded_date_rejects_all():
    ok, rej = parse([ch("T", "X", eff="2026-03-01"), ch("T", "Y", eff="2026-03-01")])
    assert ok == [] and reasons(rej) == ["conflicting_duplicate"] * 2


def _postings(rows):
    return parse_postings((i + 2, dict(zip(POSTING_COLUMNS, r))) for i, r in enumerate(rows))


def test_postings_amounts_are_exact_cents():
    ok, rej = _postings([("p1", "A", "2026-01-01", "10.10"), ("p2", "A", "2026-01-01", "-0.3"),
                         ("p3", "A", "2026-01-01", "1.005"), ("p4", "A", "2026-01-01", "NaN"),
                         ("p5", "A", "2026-01-01", "abc"), ("p6", "A", "01/02/2026", "1")])
    assert [(p.posting_id, p.amount_cents) for p in ok] == [("p1", 1010), ("p2", -30)]
    assert reasons(rej) == ["bad_amount", "bad_amount", "bad_amount", "bad_posting_date"]


def test_posting_duplicates_and_conflicts():
    ok, rej = _postings([("p1", "A", "2026-01-01", "1"), ("p1", "A", "2026-01-01", "1.00"),
                         ("p2", "A", "2026-01-01", "1"), ("p2", "B", "2026-01-01", "1"),
                         ("p2", "A", "2026-01-01", "1")])
    assert [p.posting_id for p in ok] == ["p1"]
    assert reasons(rej) == ["conflicting_duplicate"] * 3 + ["duplicate"]
