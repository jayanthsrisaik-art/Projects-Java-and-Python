from conftest import make_config
from uptimeledger import intervals as iv
from uptimeledger.config import ServiceConfig
from uptimeledger.timeparse import parse_ts

T0 = parse_ts("2026-01-01T00:00:00Z")
SVC = ServiceConfig("api", ("a", "b", "c"), 2, 0.99)


def insert(conn, rows):
    conn.executemany("INSERT INTO probes VALUES ('api', ?, ?, ?, 1, 0)", rows)


def test_sql_islands_merge_runs_and_split_on_silence(conn):
    # a: up at 0,60,120, then silent until 600 (stale 150 -> unknown 270..600), down 600,660
    insert(conn, [("a", T0, 1), ("a", T0 + 60, 1), ("a", T0 + 120, 1),
                  ("a", T0 + 600, 0), ("a", T0 + 660, 0), ("a", T0 + 720, 1)])
    out = iv.region_intervals(conn, make_config())
    assert out[("api", "a")] == [
        (T0, T0 + 270, "up"),
        (T0 + 600, T0 + 720, "down"),
        (T0 + 720, T0 + 870, "up"),
    ]


def test_sql_probe_just_before_window_covers_its_start(conn):
    cfg = make_config(window={"start": "2026-01-01T00:01:00Z", "end": "2026-01-01T00:03:00Z"})
    insert(conn, [("a", T0 + 10, 0), ("a", T0 - 500, 1)])  # second is too old to matter
    assert iv.region_intervals(conn, cfg)[("api", "a")] == [(T0 + 60, T0 + 160, "down")]


def test_quorum_rule():
    assert iv.quorum_state(["down", "down", "up"], 2) == "down"
    assert iv.quorum_state(["up", "up", "unknown"], 2) == "up"
    assert iv.quorum_state(["up", "down", "unknown"], 2) == "unknown"
    assert iv.quorum_state(["down", "up", "up"], 1) == "down"  # quorum 1: any failure


def test_single_region_failure_is_not_an_outage():
    regions = {"a": [(0, 100, "down")], "b": [(0, 100, "up")], "c": [(0, 100, "up")]}
    assert iv.service_timeline(regions, SVC, [], 0, 100, 0) == [(0, 100, "up")]


def test_overlap_of_two_regions_defines_the_outage():
    regions = {
        "a": [(0, 30, "up"), (30, 300, "down"), (300, 400, "up")],
        "b": [(0, 50, "up"), (50, 350, "down"), (350, 400, "up")],
        "c": [(0, 400, "up")],
    }
    assert iv.service_timeline(regions, SVC, [], 0, 400, 90) == [
        (0, 50, "up"), (50, 300, "down"), (300, 400, "up")]


def test_maintenance_overrides_and_is_clipped_to_window():
    regions = {r: [(0, 400, "down")] for r in "abc"}
    tl = iv.service_timeline(regions, SVC, [(-50, 100), (90, 150)], 0, 400, 0)
    assert tl == [(0, 150, "maintenance"), (150, 400, "down")]


def test_missing_regions_make_time_unknown():
    regions = {"a": [(0, 100, "up")]}
    assert iv.service_timeline(regions, SVC, [], 0, 100, 0) == [(0, 100, "unknown")]


def test_debounce_only_absorbs_blips_between_up_time():
    runs = [(0, 10, "up"), (10, 50, "down"), (50, 100, "up"),
            (100, 140, "down"), (140, 200, "unknown"), (200, 400, "down")]
    assert iv.debounce(runs, 60) == [(0, 100, "up"), (100, 140, "down"),
                                     (140, 200, "unknown"), (200, 400, "down")]
    assert iv.debounce([(0, 30, "down"), (30, 100, "up")], 60) == [(0, 100, "up")]
    assert iv.debounce([(0, 30, "down")], 60) == [(0, 30, "down")]


def test_split_days_cuts_at_utc_midnight():
    mid = parse_ts("2026-04-01T00:00:00Z")
    pieces = list(iv.split_days([(mid - 100, mid + 86_400 + 5, "down")]))
    assert [(e - s) for _, s, e, _ in pieces] == [100, 86_400, 5]
    assert [d for d, *_ in pieces] == [mid - 86_400, mid, mid + 86_400]


def test_incidents_merge_close_down_runs_and_list_regions():
    runs = [(0, 100, "up"), (100, 200, "down"), (200, 300, "up"), (300, 350, "down"),
            (350, 2000, "up"), (2000, 2100, "down")]
    regions = {"a": [(90, 360, "down")], "b": [(100, 210, "down"), (1990, 2100, "down")],
               "c": [(0, 3000, "up")]}
    incs = iv.incidents(runs, 300, regions)
    assert [(i["start_ts"], i["end_ts"], i["downtime_s"], i["down_runs"]) for i in incs] == [
        (100, 350, 150, 2), (2000, 2100, 100, 1)]
    assert incs[0]["regions_affected"] == ["a", "b"] and incs[1]["regions_affected"] == ["b"]


def test_merge_spans():
    assert iv.merge_spans([(5, 10), (0, 3), (3, 4), (9, 12)]) == [(0, 4), (5, 12)]
