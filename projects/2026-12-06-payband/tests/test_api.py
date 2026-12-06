import json

import pytest
from fastapi.testclient import TestClient

from conftest import SAMPLES
from payband.api import create_app
from payband.generate import generate
from payband.model import SalaryModel, jobs_frame
from payband.store import build, connect, ingest_records


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    d = tmp_path_factory.mktemp("api")
    db, model = d / "p.db", d / "m.pkl"
    postings, _ = generate(n_jobs=500, seed=33)
    conn = connect(db)
    ingest_records(conn, postings)
    build(conn)
    SalaryModel().fit(jobs_frame(conn)).save(model)
    conn.close()
    return TestClient(create_app(str(db), str(model)))


def test_health(client):
    r = client.get("/health").json()
    assert r["status"] == "ok" and r["model_loaded"] and r["jobs"] > 300


def test_parse_endpoint(client):
    r = client.post("/parse", json={"text": "18-22 LPA", "country": "IN"}).json()
    assert (r["min"], r["max"], r["currency"], r["period"]) == (1800000, 2200000, "INR", "year")


def test_estimate_uses_disclosed_salary(client):
    req = json.loads((SAMPLES / "estimate_requests.json").read_text())[1]
    r = client.post("/estimate", json=req).json()
    assert r["source"] == "disclosed" and r["annual_usd"] == {"low": 120000, "mid": 130000, "high": 140000}


def test_estimate_without_salary(client):
    req = json.loads((SAMPLES / "estimate_requests.json").read_text())[0]
    r = client.post("/estimate", json=req).json()
    a = r["annual_usd"]
    assert r["source"] == "estimated" and a["low"] <= a["mid"] <= a["high"]
    assert 60_000 < a["mid"] < 400_000  # senior US data engineer


def test_estimate_respects_up_to_bound(client):
    req = json.loads((SAMPLES / "estimate_requests.json").read_text())[2]
    req["salary_text"] = "Up to €20.000"  # far below any estimate
    a = client.post("/estimate", json=req).json()["annual_usd"]
    assert a["high"] == pytest.approx(20000 * 1.08) and a["low"] < a["mid"] < a["high"]


def test_jobs_listing_and_detail(client):
    jobs = client.get("/jobs", params={"disclosed": False, "limit": 5}).json()
    assert len(jobs) == 5 and all(j["salary_kind"] is None for j in jobs)
    d = client.get(f"/jobs/{jobs[0]['job_id']}").json()
    assert d["job_id"] == jobs[0]["job_id"] and d["postings"]
    assert client.get("/jobs/does-not-exist").status_code == 404


def test_validation_and_missing_model(tmp_path):
    db = tmp_path / "empty.db"
    connect(db).close()
    c = TestClient(create_app(str(db), str(tmp_path / "missing.pkl")))
    body = {"company": "A", "title": "Data Engineer", "location": "Berlin", "country": "DE"}
    assert c.post("/estimate", json=body).status_code == 503
    assert c.post("/estimate", json={**body, "country": "DEU"}).status_code == 422
