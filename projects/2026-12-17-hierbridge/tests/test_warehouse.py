import csv
import sqlite3
from pathlib import Path

import pytest

from hierbridge import warehouse as wh
from hierbridge.inputs import CHANGE_COLUMNS, POSTING_COLUMNS

SAMPLES = Path(__file__).resolve().parents[1] / "samples"


@pytest.fixture
def sample_db(tmp_path):
    db = tmp_path / "wh.db"
    wh.build(SAMPLES / "changes.csv", SAMPLES / "postings.csv", db)
    con = sqlite3.connect(db)
    yield con
    con.close()


def write(path, cols, rows):
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        w.writerows(rows)
    return path


def by_node(rows):
    return {r["node_id"]: (r["direct_cents"], r["rolled_cents"]) for r in rows}


def test_as_was_rolls_up_through_hierarchy_on_posting_date(sample_db):
    rows = by_node(wh.rollup(sample_db, "as-was", "2026-01-01", "2026-06-30"))
    # DATA's January posting (500) was under ENG; its March posting (700) under PROD.
    assert rows["ENG"] == (0, 100000 + 60000 + 12000 + 50000)
    assert rows["PROD"] == (0, 70000 + 9050)
    assert rows["CO"][1] == 408550


def test_as_is_restates_and_follows_merges(sample_db):
    rows = by_node(wh.rollup(sample_db, "as-is", "2026-01-01", "2026-06-30", "2026-12-31"))
    assert rows["PLAT"] == (172000, 172000)     # QA merged into PLAT on 2026-06-01
    assert "QA" not in rows
    assert rows["PROD"][1] == 50000 + 70000 + 9050  # DATA sits under PROD today
    assert rows["GLOBAL"][1] == 100000           # EMEA's February posting restated


def test_rollups_reconcile_to_posting_total(sample_db):
    for mode, rd in (("as-was", None), ("as-is", "2026-12-31"), ("as-is", "2026-02-01")):
        rows = wh.rollup(sample_db, mode, "2026-01-01", "2026-12-31", rd)
        assert wh.reconcile(sample_db, rows, "2026-01-01", "2026-12-31")["ok"]


def test_as_is_on_early_report_date_puts_later_nodes_in_unmapped(sample_db):
    rows = wh.rollup(sample_db, "as-is", "2026-01-01", "2026-12-31", "2026-02-01")
    unmapped = {r["name"]: r["direct_cents"] for r in rows if r["node_id"] == "UNMAPPED"}
    # ML was created on 2026-02-15, so its March posting has no home on 2026-02-01.
    assert unmapped == {"not_active_on_report_date": 9050}
    # GLOBAL did not exist on 2026-02-01: nothing may be rolled into it.
    assert "GLOBAL" not in by_node(rows)


def test_as_is_requires_report_date(sample_db):
    with pytest.raises(ValueError):
        wh.rollup(sample_db, "as-is", "2026-01-01", "2026-12-31")


def test_path_at(sample_db):
    assert [p["node_id"] for p in wh.path_at(sample_db, "ML", "2026-03-15")] == ["CO", "PROD", "DATA", "ML"]
    assert wh.path_at(sample_db, "QA", "2026-07-01") == []


def test_successor_chain_and_closed_without_successor(tmp_path):
    ch = write(tmp_path / "c.csv", CHANGE_COLUMNS, [
        ("1", "R", "", "", "active", "", "2026-01-01", ""),
        ("2", "A", "R", "", "active", "", "2026-01-01", ""),
        ("3", "B", "R", "", "active", "", "2026-01-01", ""),
        ("4", "C", "R", "", "active", "", "2026-01-01", ""),
        ("5", "D", "R", "", "active", "", "2026-01-01", ""),
        ("6", "A", "", "", "closed", "B", "2026-02-01", ""),
        ("7", "B", "", "", "closed", "C", "2026-03-01", ""),
        ("8", "D", "", "", "closed", "", "2026-03-01", ""),
    ])
    po = write(tmp_path / "p.csv", POSTING_COLUMNS, [("p1", "A", "2026-01-10", "5"), ("p2", "D", "2026-01-10", "7")])
    wh.build(ch, po, tmp_path / "w.db")
    con = sqlite3.connect(tmp_path / "w.db")
    assert wh.resolve_successor(con, "A", "2026-04-01") == ("C", "merged")
    assert wh.resolve_successor(con, "A", "2026-02-15") == ("B", "merged")
    assert wh.resolve_successor(con, "D", "2026-04-01") == (None, "closed_without_successor")
    rows = wh.rollup(con, "as-is", "2026-01-01", "2026-12-31", "2026-04-01")
    assert by_node(rows)["C"] == (500, 500)
    assert by_node(rows)["UNMAPPED"] == (700, 700)


def test_check_detects_corruption(sample_db):
    assert wh.check(sample_db) == []
    sample_db.execute("DELETE FROM bridge WHERE ancestor_id='CO' AND descendant_id='ML'")
    problems = wh.check(sample_db)
    assert any("cross-check" in p for p in problems)
    assert any("levels" in p for p in problems)


def test_cross_check_catches_wrong_ancestor(sample_db):
    sample_db.execute("UPDATE bridge SET ancestor_id='SALES' WHERE ancestor_id='ENG' AND descendant_id='PLAT'")
    assert wh.cross_check(sample_db)


def test_build_is_deterministic_and_atomic(tmp_path):
    a, b = tmp_path / "a.db", tmp_path / "b.db"
    wh.build(SAMPLES / "changes.csv", SAMPLES / "postings.csv", a)
    wh.build(SAMPLES / "changes.csv", SAMPLES / "postings.csv", b)
    dump = lambda p: list(sqlite3.connect(p).iterdump())  # noqa: E731
    assert dump(a) == dump(b)
    bad = write(tmp_path / "bad.csv", ("change_id", "node_id"), [("1", "A")])
    with pytest.raises(ValueError):
        wh.build(bad, SAMPLES / "postings.csv", a)
    assert dump(a) == dump(b)  # failed rebuild left the previous warehouse untouched
