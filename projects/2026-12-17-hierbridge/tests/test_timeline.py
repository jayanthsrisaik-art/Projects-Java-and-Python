import random

from hierbridge.timeline import OPEN_END, bridge_rows, build_timeline, node_rows

from helpers import ch, parse


def tl(rows):
    ok, rej = parse(rows)
    assert rej == []
    return build_timeline(ok)


def reasons(t):
    return {r.row_ref: r.reason for r in t.rejects}


BASE = [ch("R"), ch("A", "R"), ch("B", "R"), ch("A1", "A"), ch("A2", "A")]


def test_versions_are_contiguous_and_open_ended():
    t = tl(BASE + [ch("A1", "B", eff="2026-02-01"), ch("B", "R", eff="2026-03-01", name="Bee")])
    assert [(v.valid_from, v.valid_to) for v in t.versions] == [
        ("2026-01-01", "2026-02-01"), ("2026-02-01", "2026-03-01"), ("2026-03-01", OPEN_END)]
    assert t.version_at("2026-02-15").nodes["A1"][0] == "B"
    assert t.version_at("2025-12-31") is None


def test_noop_change_does_not_create_version():
    t = tl(BASE + [ch("A1", "A", eff="2026-02-01")])
    assert len(t.versions) == 1


def test_same_day_parent_and_child_creation_in_any_order():
    t = tl([ch("C", "P", eff="2026-01-05", cid="z1"), ch("P", None, eff="2026-01-05", cid="z2")])
    assert t.rejects == [] and t.versions[0].nodes["C"][0] == "P"


def test_unknown_parent_cascades_to_grandchildren():
    t = tl(BASE + [ch("X", "NOPE", eff="2026-02-01", cid="x"), ch("Y", "X", eff="2026-02-01", cid="y")])
    assert reasons(t) == {"x": "unknown_parent", "y": "unknown_parent"}


def test_cycle_rejects_only_the_moved_edge():
    t = tl(BASE + [ch("A", "A1", eff="2026-02-01", cid="cyc"), ch("A1", "A", eff="2026-02-01", name="renamed", cid="ren")])
    assert reasons(t) == {"cyc": "cycle"}
    assert t.versions[-1].nodes["A1"] == ("A", "renamed")


def test_two_way_swap_cycle_rejects_both_moves():
    t = tl(BASE + [ch("A", "B", eff="2026-02-01", cid="m1"), ch("B", "A", eff="2026-02-01", cid="m2")])
    assert reasons(t) == {"m1": "cycle", "m2": "cycle"}


def test_close_with_children_rejected_unless_children_move_same_day():
    t = tl(BASE + [ch("A", status="closed", eff="2026-02-01", cid="cl")])
    assert reasons(t) == {"cl": "close_with_children"}
    t = tl(BASE + [ch("A", status="closed", merged="B", eff="2026-02-01", cid="cl"),
                   ch("A1", "B", eff="2026-02-01"), ch("A2", "B", eff="2026-02-01")])
    assert t.rejects == [] and t.merges == [("A", "2026-02-01", "B")]
    assert "A" not in t.versions[-1].nodes


def test_close_inactive_and_bad_merge_target():
    t = tl(BASE + [ch("ZZ", status="closed", eff="2026-02-01", cid="a"),
                   ch("A1", status="closed", merged="GONE", eff="2026-02-01", cid="b")])
    assert reasons(t) == {"a": "close_inactive", "b": "bad_merge_target"}


def test_reactivation_after_close():
    t = tl(BASE + [ch("A2", status="closed", eff="2026-02-01"), ch("A2", "B", eff="2026-04-01")])
    assert "A2" not in t.version_at("2026-03-01").nodes
    assert t.version_at("2026-04-01").nodes["A2"][0] == "B"


def test_result_independent_of_input_order():
    rows = BASE + [ch("A1", "B", eff="2026-02-01"), ch("A", status="closed", merged="B", eff="2026-03-01"),
                   ch("A2", "B", eff="2026-03-01"), ch("C", "R", eff="2026-02-10"), ch("A2", "C", eff="2026-04-01")]
    ref = bridge_rows(tl(rows))
    for seed in range(5):
        shuffled = rows[:]
        random.Random(seed).shuffle(shuffled)
        assert bridge_rows(tl(shuffled)) == ref


def test_bridge_coalesces_unchanged_ancestry():
    t = tl(BASE + [ch("A2", "B", eff="2026-02-01"), ch("B", "R", name="renamed", eff="2026-03-01")])
    rows = {(a, d, depth): (f, to) for a, d, depth, f, to in bridge_rows(t)}
    # R stays A1's grandparent across all versions: a single row.
    assert rows[("R", "A1", 2)] == ("2026-01-01", OPEN_END)
    assert rows[("A", "A2", 1)] == ("2026-01-01", "2026-02-01")
    assert rows[("B", "A2", 1)] == ("2026-02-01", OPEN_END)
    # Name change creates a new dimension row but no new bridge row.
    dims = [r for r in node_rows(t) if r[0] == "B"]
    assert [(r[1], r[5], r[6]) for r in dims] == [("B", "2026-01-01", "2026-03-01"), ("renamed", "2026-03-01", OPEN_END)]
    assert [r[4] for r in node_rows(t) if r[0] == "A2"] == ["R/A/A2", "R/B/A2"]
