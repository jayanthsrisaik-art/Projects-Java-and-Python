import pytest

from conftest import make_config
from uptimeledger.ingest import load_maintenance, load_probes


def write(tmp_path, name, text):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def test_dedupe_and_conflicting_duplicates_fail_wins(conn, tmp_path):
    p = write(tmp_path, "p.csv", "ts,service,region,ok,latency_ms\n"
              "2026-01-01T00:00:00Z,api,a,1,10\n"
              "2026-01-01T05:30:00+05:30,api,a,1,10\n"   # same instant, other offset
              "2026-01-01T00:01:00Z,api,a,1,10\n"
              "2026-01-01T00:01:00Z,api,a,0,10\n")
    q = load_probes(conn, p, make_config())
    assert q == {"probe_rows_accepted": 4, "probe_rows_quarantined": 0,
                 "duplicate_rows_collapsed": 2, "conflicting_duplicate_instants": 1}
    rows = conn.execute("SELECT ts % 3600, ok, copies FROM probes ORDER BY ts").fetchall()
    assert rows == [(0, 1, 2), (60, 0, 2)]


def test_quarantine_reasons(conn, tmp_path):
    p = write(tmp_path, "p.csv", "ts,service,region,ok,latency_ms\n"
              "2026-01-01 00:00:00,api,a,1,1\n"
              "2026-01-01T00:00:00Z,web,a,1,1\n"
              "2026-01-01T00:00:00Z,api,z,1,1\n"
              "2026-01-01T00:00:00Z,api,a,perhaps,1\n"
              "2026-01-01T00:00:00Z,api,a,UP,fast\n"
              "2026-01-01T00:00:00Z,api,a,DOWN,\n")
    q = load_probes(conn, p, make_config())
    assert q["probe_rows_accepted"] == 1 and q["probe_rows_quarantined"] == 5
    reasons = [r for (r,) in conn.execute("SELECT reason FROM quarantine ORDER BY src_line")]
    assert reasons[0].startswith("timestamp without UTC offset")
    assert reasons[1] == "unknown service 'web'"
    assert reasons[2] == "unknown region 'z' for service 'api'"
    assert reasons[3].startswith("invalid ok value")
    assert reasons[4].startswith("invalid latency_ms")
    assert conn.execute("SELECT ok FROM probes").fetchall() == [(0,)]


def test_missing_columns_is_an_error(conn, tmp_path):
    p = write(tmp_path, "p.csv", "time,service,region,ok\n")
    with pytest.raises(ValueError, match="missing columns"):
        load_probes(conn, p, make_config())


def test_maintenance_validation(conn, tmp_path):
    p = write(tmp_path, "m.csv", "service,start,end\n"
              "api,2026-01-01T00:10:00Z,2026-01-01T00:20:00Z\n"
              "api,2026-01-01T00:20:00Z,2026-01-01T00:10:00Z\n"
              "web,2026-01-01T00:10:00Z,2026-01-01T00:20:00Z\n"
              "api,soon,2026-01-01T00:20:00Z\n")
    q = load_maintenance(conn, p, make_config())
    assert q == {"maintenance_windows": 1, "maintenance_rows_quarantined": 3}
