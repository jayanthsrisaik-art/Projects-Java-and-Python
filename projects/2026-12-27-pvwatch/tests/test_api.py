from fastapi.testclient import TestClient

from pvwatch.api import create_app


def test_read_endpoints(sample_db):
    c = TestClient(create_app(sample_db))
    h = c.get("/health").json()
    assert h["status"] == "ok" and h["train_end"] == "2025-05-01"
    sites = c.get("/sites").json()
    assert len(sites) == 6
    daily = c.get("/sites/S005/daily", params={"start": "2025-05-18", "end": "2025-05-22"}).json()
    assert len(daily) == 5 and all(d["score"] < 0.2 for d in daily if d["valid"])
    assert c.get("/sites/NOPE/daily").status_code == 404
    assert c.get("/sites/S005/daily", params={"method": "bogus"}).status_code == 422
    open_alerts = c.get("/alerts", params={"status": "open"}).json()
    assert [a["site_id"] for a in open_alerts] == ["S002"]
    assert open_alerts[0]["cause"] == "soiling" and "ramp_slope" in open_alerts[0]["evidence"]


def test_ingest_and_rescore(copy_db):
    c = TestClient(create_app(copy_db))
    body = "site_id,ts,ac_kwh\nS001,2025-06-30T12:00,1.5\nS001,2025-06-30T13:00,abc\n"
    r = c.post("/telemetry", content=body, headers={"content-type": "text/csv"})
    assert r.status_code == 200
    rep = r.json()
    assert rep["quarantine_reasons"] == {"bad_value": 1}
    # the 12:00 reading is either new, identical to the stored one, or conflicts with it
    assert rep["inserted"] + rep.get("already_loaded", 0) + rep["quarantine_reasons"].get("conflicts_with_stored", 0) == 1
    bad = c.post("/telemetry", content="nope", headers={"content-type": "text/csv"})
    assert bad.status_code == 422
    rs = c.post("/rescore").json()
    assert rs["train_end"] == "2025-05-01" and rs["alerts"]["ml"] >= 1
