import json
import shutil
import sqlite3

import pytest

from conftest import EXPECTED, SAMPLES
from uptimeledger.cli import main
from uptimeledger.config import Config
from uptimeledger.pipeline import build, export
from uptimeledger.synth import write_sample
from uptimeledger.timeparse import parse_ts

TOLERANCE_S = 90  # one probe interval plus jitter


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    d = tmp_path_factory.mktemp("run")
    cfg = Config.load(SAMPLES / "config.json")
    res = build(SAMPLES / "probes.csv", SAMPLES / "maintenance.csv", cfg, d / "uptime.db")
    export(d / "uptime.db", d / "out")
    return d, res


def test_sample_generator_is_deterministic(tmp_path):
    write_sample(tmp_path)
    for name in ("probes.csv", "maintenance.csv", "config.json", "truth.json"):
        assert (tmp_path / name).read_bytes() == (SAMPLES / name).read_bytes(), name


def test_detected_incidents_match_ground_truth(built):
    _, res = built
    truth = json.loads((SAMPLES / "truth.json").read_text())["incidents"]
    found = [(i["service"], i["start_ts"], i["end_ts"]) for i in res["incidents"]]
    assert len(found) == len(truth)
    for t, (svc, s, e) in zip(truth, found):
        assert svc == t["service"]
        assert abs(s - parse_ts(t["start"])) <= TOLERANCE_S
        assert abs(e - parse_ts(t["end"])) <= TOLERANCE_S


def test_quorum_blip_and_single_region_events_are_not_incidents(built):
    _, res = built
    blip, flaky = parse_ts("2026-03-31T21:30:00Z"), parse_ts("2026-03-31T20:30:00Z")
    lone = parse_ts("2026-04-01T07:30:00Z")
    for inc in res["incidents"]:
        for t in (blip, flaky, lone):
            assert not inc["start_ts"] - 600 <= t <= inc["end_ts"] + 600


def test_maintenance_and_silence_are_not_downtime(built):
    _, res = built
    tl = res["timelines"]["checkout"]
    m0, m1 = parse_ts("2026-04-01T02:00:00Z"), parse_ts("2026-04-01T02:30:00Z")
    assert (m0, m1, "maintenance") in tl
    u0, u1 = parse_ts("2026-04-01T03:00:00Z"), parse_ts("2026-04-01T03:20:00Z")
    unknown = [r for r in tl if r[2] == "unknown" and r[0] < u1 and r[1] > u0]
    assert len(unknown) == 1
    assert abs(unknown[0][0] - u0) <= 150 + TOLERANCE_S and abs(unknown[0][1] - u1) <= TOLERANCE_S
    # us-east alone going silent 22:00-23:00 keeps the service up
    assert any(s <= parse_ts("2026-03-31T22:00:00Z") and e >= parse_ts("2026-03-31T23:00:00Z")
               and st == "up" for s, e, st in tl)


def test_midnight_incident_is_split_across_days_and_months(built):
    _, res = built
    daily = res["daily"]
    inc = next(i for i in res["incidents"] if i["start_ts"] > parse_ts("2026-03-31T23:00:00Z"))
    midnight = parse_ts("2026-04-01T00:00:00Z")
    march_part = midnight - inc["start_ts"]
    april_part = inc["end_ts"] - midnight
    first = next(i for i in res["incidents"] if i["service"] == "checkout")
    assert daily[("checkout", "2026-03-31")]["down"] == first["downtime_s"] + march_part
    assert daily[("checkout", "2026-04-01")]["down"] == april_part
    months = {r["month"]: r for r in res["sla"] if r["service"] == "checkout"}
    assert months["2026-03"]["downtime_s"] == daily[("checkout", "2026-03-31")]["down"]


def test_every_second_of_the_window_is_accounted(built):
    _, res = built
    cfg = Config.load(SAMPLES / "config.json")
    for svc in cfg.services:
        secs = sum(sum(c.values()) for (s, _), c in res["daily"].items() if s == svc)
        assert secs == cfg.end - cfg.start


def test_exports_match_golden_files(built):
    d, _ = built
    for f in EXPECTED.iterdir():
        assert (d / "out" / f.name).read_text() == f.read_text(), f.name


def test_rebuild_is_idempotent(built, tmp_path):
    d, _ = built
    cfg = Config.load(SAMPLES / "config.json")
    db = tmp_path / "uptime.db"
    shutil.copy(d / "uptime.db", db)  # rebuild over an existing ledger
    build(SAMPLES / "probes.csv", SAMPLES / "maintenance.csv", cfg, db)
    export(db, tmp_path / "out")
    for f in (d / "out").iterdir():
        assert (tmp_path / "out" / f.name).read_bytes() == f.read_bytes()
    assert not (tmp_path / "uptime.db.tmp").exists()


def test_unknown_policy_down_counts_silence_against_the_sla(tmp_path):
    raw = json.loads((SAMPLES / "config.json").read_text())
    raw["unknown_policy"] = "down"
    res = build(SAMPLES / "probes.csv", SAMPLES / "maintenance.csv", Config.from_dict(raw), tmp_path / "u.db")
    apr = next(r for r in res["sla"] if r["service"] == "checkout" and r["month"] == "2026-04")
    c = res["daily"][("checkout", "2026-04-01")]
    assert apr["downtime_s"] == c["down"] + c["unknown"]
    assert apr["eligible_s"] == c["up"] + c["down"] + c["unknown"]


def test_cli_build_and_bad_config(tmp_path, capsys):
    rc = main(["build", "--probes", str(SAMPLES / "probes.csv"), "--maintenance",
               str(SAMPLES / "maintenance.csv"), "--config", str(SAMPLES / "config.json"),
               "--db", str(tmp_path / "u.db"), "--out", str(tmp_path / "out")])
    assert rc == 0
    out = capsys.readouterr().out
    assert "incident checkout" in out and "BREACH" in out
    rows = sqlite3.connect(tmp_path / "u.db").execute("SELECT COUNT(*) FROM incidents").fetchone()
    assert rows == (3,)
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"window": {"start": "2026-01-01T00:00:00Z", "end": "2026-01-01T00:00:00Z"}}))
    assert main(["build", "--probes", "x", "--config", str(bad)]) == 2
