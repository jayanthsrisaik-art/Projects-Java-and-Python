import os

import numpy as np
import pytest

from pvwatch import model, sim, store


def build(d, cfg, path):
    conn = store.connect(path)
    store.ingest_sites(conn, os.path.join(d, "sites.csv"))
    store.ingest_weather(conn, os.path.join(d, "weather.csv"))
    store.ingest_telemetry(conn, os.path.join(d, "telemetry.csv"))
    te = sim.train_end_date(cfg)
    model.compute_expected(conn, te)
    model.compute_daily(conn, te)
    return conn, te


def test_healthy_fleet_scores_near_one(clean_fleet, tmp_path):
    d, cfg = clean_fleet
    conn, te = build(d, cfg, str(tmp_path / "c.db"))
    for m in model.METHODS:
        s = np.array([r[0] for r in conn.execute(
            "SELECT score FROM daily WHERE method=? AND valid=1 AND date>=?", (m, te))])
        assert len(s) > 100
        assert abs(np.median(s) - 1.0) < 0.03, m
        assert np.percentile(s, 5) > 0.85, m


def test_no_leakage_from_after_commissioning(clean_fleet, tmp_path):
    """Corrupting a site's post-commissioning telemetry must not change its
    learned expectation (the corrector sees only pre-train_end data) nor its
    peer expectation (leave-one-out)."""
    d, cfg = clean_fleet
    conn, te = build(d, cfg, str(tmp_path / "l.db"))
    before = conn.execute("SELECT ts, ml_kwh, peer_kwh FROM expected WHERE site_id='S001' ORDER BY ts").fetchall()
    other = conn.execute("SELECT peer_kwh FROM expected WHERE site_id='S002' AND ts>=? ORDER BY ts", (te,)).fetchall()
    with conn:
        conn.execute("UPDATE telemetry SET ac_kwh = ac_kwh * 0.3 WHERE site_id='S001' AND ts >= ?", (te,))
    model.compute_expected(conn, te)
    after = conn.execute("SELECT ts, ml_kwh, peer_kwh FROM expected WHERE site_id='S001' ORDER BY ts").fetchall()
    assert [tuple(r) for r in before] == [tuple(r) for r in after]
    other_after = conn.execute("SELECT peer_kwh FROM expected WHERE site_id='S002' AND ts>=? ORDER BY ts", (te,)).fetchall()
    assert [tuple(r) for r in other] != [tuple(r) for r in other_after]  # S001 is S002's peer


def test_corrector_learns_a_horizon_obstruction():
    rng = np.random.default_rng(0)
    n = 3000
    elev = rng.uniform(1, 70, n)
    az = rng.uniform(70, 290, n)
    kt = rng.uniform(0.2, 0.8, n)
    temp = rng.uniform(0, 30, n)
    prior = rng.uniform(0.5, 5.0, n)
    shaded = (elev < 20) & (az < 120)
    actual = prior * np.where(shaded, 0.4, 0.9) * (1 + rng.normal(0, 0.03, n))
    feats = np.column_stack([elev, az, kt, temp, prior / 6.0])
    c = model.Corrector().fit(feats, prior, actual, ac_kw=6.0)
    pred = c.predict(feats, prior, ac_kw=6.0) / prior
    assert np.median(pred[shaded]) == pytest.approx(0.4, abs=0.05)
    assert np.median(pred[~shaded]) == pytest.approx(0.9, abs=0.03)


def test_corrector_ignores_outage_hours_and_falls_back_when_data_is_thin():
    prior = np.full(50, 2.0)
    feats = np.zeros((50, 5))
    actual = np.full(50, 1.8)
    actual[:10] = 0.0  # outage hours are excluded from training
    c = model.Corrector().fit(feats, prior, actual, ac_kw=5.0)
    assert not c.fitted and c.fallback == pytest.approx(0.9)
    assert np.allclose(c.predict(feats, prior, 5.0), 1.8)


def test_comms_gap_day_is_invalid_not_zero(clean_fleet, tmp_path):
    d, cfg = clean_fleet
    conn, te = build(d, cfg, str(tmp_path / "g.db"))
    day = "2025-05-10"
    with conn:
        conn.execute("DELETE FROM telemetry WHERE site_id='S003' AND ts >= ? AND ts < ? AND ts NOT LIKE ?",
                     (day, "2025-05-11", "%T12:00"))
    model.compute_daily(conn, te)
    r = conn.execute("SELECT valid, coverage FROM daily WHERE site_id='S003' AND date=? AND method='ml'", (day,)).fetchone()
    assert r["valid"] == 0 and r["coverage"] < model.MIN_COVERAGE
