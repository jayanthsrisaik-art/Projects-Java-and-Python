import random

import pytest

from pvwatch import store

SITES = "site_id,region,lat,dc_kw,ac_kw,tilt_deg,azimuth_deg\nA,R1,35,6,5,20,180\nB,R1,35,8,7,20,180\n"


@pytest.fixture
def conn(tmp_path):
    c = store.connect(str(tmp_path / "t.db"))
    store.ingest_sites(c, SITES)
    return c


def csv(*rows):
    return "site_id,ts,ac_kwh\n" + "\n".join(rows) + "\n"


def test_valid_rows_load_and_night_tare_is_clamped(conn):
    rep = store.ingest_telemetry(conn, csv("A,2025-06-01T12:00,3.5", "A,2025-06-01T04:00,-0.01"))
    assert rep["inserted"] == 2 and rep["night_tare_clamped"] == 1
    assert conn.execute("SELECT ac_kwh FROM telemetry WHERE ts='2025-06-01T04:00'").fetchone()[0] == 0.0


@pytest.mark.parametrize("row,reason", [
    ("A,2025-13-01T12:00,1.0", "bad_timestamp"),
    ("A,2025-06-01T12:30,1.0", "bad_timestamp"),
    ("Z,2025-06-01T12:00,1.0", "unknown_site"),
    ("A,2025-06-01T12:00,n/a", "bad_value"),
    ("A,2025-06-01T12:00,-3", "bad_value"),
    ("A,2025-06-01T12:00,9.9", "exceeds_ac_rating"),
    ("A,2025-06-01T12:00", "wrong_field_count"),
])
def test_invalid_rows_are_quarantined_with_reason(conn, row, reason):
    rep = store.ingest_telemetry(conn, csv(row))
    assert rep["inserted"] == 0
    assert rep["quarantine_reasons"] == {reason: 1}
    assert conn.execute("SELECT reason FROM quarantine").fetchone()[0] == reason


def test_identical_duplicates_collapse(conn):
    rep = store.ingest_telemetry(conn, csv("A,2025-06-01T12:00,3.5", "A,2025-06-01T12:00,3.5"))
    assert rep["inserted"] == 1 and rep["duplicates_collapsed"] == 1


def test_conflicting_duplicates_are_dropped_regardless_of_order(tmp_path):
    rows = ["A,2025-06-01T12:00,3.5", "A,2025-06-01T12:00,4.2", "B,2025-06-01T12:00,5.0"]
    results = []
    for i in range(4):
        c = store.connect(str(tmp_path / f"o{i}.db"))
        store.ingest_sites(c, SITES)
        random.Random(i).shuffle(rows)
        store.ingest_telemetry(c, csv(*rows))
        results.append(sorted(tuple(r) for r in c.execute("SELECT site_id, ts, ac_kwh FROM telemetry")))
    assert all(r == [("B", "2025-06-01T12:00", 5.0)] for r in results)


def test_reingest_is_idempotent_and_stored_value_wins(conn):
    data = csv("A,2025-06-01T12:00,3.5", "A,2025-06-01T13:00,3.1", "Q,bad,row")
    store.ingest_telemetry(conn, data)
    again = store.ingest_telemetry(conn, data)
    assert again["inserted"] == 0 and again["already_loaded"] == 2
    assert conn.execute("SELECT COUNT(*) FROM telemetry").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM quarantine").fetchone()[0] == 1  # not duplicated
    rep = store.ingest_telemetry(conn, csv("A,2025-06-01T12:00,1.0"))
    assert rep["quarantine_reasons"] == {"conflicts_with_stored": 1}
    assert conn.execute("SELECT ac_kwh FROM telemetry WHERE ts='2025-06-01T12:00'").fetchone()[0] == 3.5


def test_weather_ingest_validates(conn):
    rep = store.ingest_weather(conn, "region,ts,ghi_wm2,t_air_c\nR1,2025-06-01T12:00,800,25\nR1,oops,1,1\n")
    assert rep["inserted"] == 1 and rep["quarantined"] == 1


def test_meta_roundtrip(conn):
    store.set_meta(conn, "k", "v1")
    store.set_meta(conn, "k", "v2")
    assert store.get_meta(conn, "k") == "v2"
    assert store.get_meta(conn, "missing", "d") == "d"
