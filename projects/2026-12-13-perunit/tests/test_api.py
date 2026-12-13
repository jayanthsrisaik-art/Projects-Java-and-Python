from fastapi.testclient import TestClient

from perunit.api import create_app


def client(model, tmp_path):
    return TestClient(create_app(model, tmp_path / "api.db"))


def test_health_and_parse(small_model, tmp_path):
    c = client(small_model, tmp_path)
    h = c.get("/health").json()
    assert h["status"] == "ok" and h["model"] == small_model.fingerprint()
    r = c.post("/parse", json={"title": "Cola 24 x 330ml Cans", "price": 7.92}).json()
    assert r["dimension"] == "volume" and r["total"] == 7920.0
    assert r["unit_price"] == 0.1 and r["unit_price_basis"] == "per 100 ml"
    assert [x["role"] for x in r["candidates"]] == ["PACK", "SIZE"]
    assert r["needs_review"] is False


def test_parse_validation_and_unparseable(small_model, tmp_path):
    c = client(small_model, tmp_path)
    assert c.post("/parse", json={"title": ""}).status_code == 422
    assert c.post("/parse", json={"title": "Cola", "price": -1}).status_code == 422
    r = c.post("/parse", json={"title": "Organic Bananas"}).json()
    assert r["dimension"] is None and r["needs_review"] is True


def test_ingest_compare_review(small_model, tmp_path):
    c = client(small_model, tmp_path)
    rows = [
        {"store": "a", "sku": "1", "observed_at": "2026-12-13", "title": "Cola 24 x 330ml", "price": 9.5, "group": "soda"},
        {"store": "b", "sku": "2", "observed_at": "2026-12-13", "title": "Cola 2 L", "price": 1.8, "group": "soda"},
        {"store": "b", "sku": "3", "observed_at": "2026-12-13", "title": "Cola 6 x 330ml", "price": 0, "group": "soda"},
    ]
    rep = c.post("/listings", json=rows).json()
    assert (rep["inserted"], rep["rejected"]) == (2, 1)
    assert c.post("/listings", json=rows).json()["unchanged"] == 2
    res = c.get("/compare/soda").json()
    assert [r["sku"] for r in res["ranked"]] == ["2", "1"]  # 0.09 vs 0.12 per 100 ml
    assert c.get("/compare/nothing").status_code == 404
    assert isinstance(c.get("/review").json(), list)
