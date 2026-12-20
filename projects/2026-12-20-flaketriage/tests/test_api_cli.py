import json

from fastapi.testclient import TestClient

from flaketriage.api import create_app
from flaketriage.cli import main

from conftest import SAMPLES


def _client(tmp_path, model):
    return TestClient(create_app(str(tmp_path / "api.db"), str(model) if model else None))


def test_api_upload_history_then_triage(tmp_path, trained_model):
    c = _client(tmp_path, trained_model)
    assert c.get("/health").json()["model_loaded"] is True
    files = sorted((SAMPLES / "junit").glob("*.xml"))
    for f in files[:-1]:
        assert c.post("/runs", content=f.read_bytes()).status_code == 200
    r = c.post("/runs", content=files[-1].read_bytes(),
               headers={"content-type": "application/xml"})
    body = r.json()
    assert r.status_code == 200 and body["created"] is True
    verdicts = {x["test_id"]: x["verdict"] for x in body["triage"]["results"]}
    assert verdicts == {"tests/test_billing.py::test_refund": "investigate",
                        "tests/test_search.py::test_query_live_index": "rerun"}
    # duplicate upload: accepted, not re-created, same verdicts
    again = c.post("/runs", content=files[-1].read_bytes()).json()
    assert again["created"] is False
    assert again["triage"]["results"] == body["triage"]["results"]
    assert c.get("/runs/shop-run-0024/triage").json()["results"] == body["triage"]["results"]
    flaky = c.get("/repos/shop/flaky-tests").json()["tests"]
    assert [t["test_id"] for t in flaky] == ["tests/test_search.py::test_query_live_index"]


def test_api_errors(tmp_path, trained_model):
    c = _client(tmp_path, trained_model)
    assert c.post("/runs", content=b"<nope").status_code == 422
    assert c.get("/runs/missing/triage").status_code == 404
    f = SAMPLES / "junit" / "0001-1.xml"
    assert c.post("/runs", content=f.read_bytes()).status_code == 200
    tampered = f.read_bytes().replace(b'time="0.12"', b'time="0.99"')
    assert c.post("/runs", content=tampered).status_code == 409
    assert c.get("/repos/shop/flaky-tests?limit=0").status_code == 422


def test_api_without_model_still_ingests(tmp_path):
    c = _client(tmp_path, None)
    r = c.post("/runs", content=(SAMPLES / "junit" / "0001-1.xml").read_bytes())
    assert r.status_code == 200 and "triage" not in r.json()
    assert c.get("/runs/shop-run-0001/triage").status_code == 503


def test_cli_end_to_end(tmp_path, capsys):
    db, model, world = tmp_path / "ci.db", tmp_path / "m.joblib", tmp_path / "ci"
    assert main(["simulate", "--out", str(world), "--seed", "5", "--repos", "3",
                 "--commits", "120"]) == 0
    assert main(["ingest", "--db", str(db), str(world)]) == 0
    assert main(["train", "--db", str(db), "--model", str(model), "--val-repos", "1",
                 "--truth", str(world / "truth.csv")]) == 0
    capsys.readouterr()
    assert main(["ingest", "--db", str(db), str(SAMPLES / "junit")]) == 0
    assert json.loads(capsys.readouterr().out)["ingested"] == 27
    assert main(["triage", "--db", str(db), "--model", str(model),
                 "--run-id", "shop-run-0024"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["failures"] == 2
    # training without --truth falls back to retry-outcome labels
    assert main(["train", "--db", str(db), "--model", str(model), "--val-repos", "1"]) == 0
    assert "retry outcomes" in capsys.readouterr().out


def test_cli_ingest_reports_rejects(tmp_path, capsys):
    bad = tmp_path / "bad.xml"
    bad.write_text("<testsuites/>")
    assert main(["ingest", "--db", str(tmp_path / "x.db"), str(bad)]) == 1
    assert "rejected" in capsys.readouterr().err
