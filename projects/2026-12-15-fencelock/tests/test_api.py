import json
import os

import pytest
from fastapi.testclient import TestClient

from conftest import FakeClock
from fencelock.api import create_app

SAMPLES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "samples")


@pytest.fixture
def env():
    clock = FakeClock()
    return clock, TestClient(create_app(clock=clock))


def test_sample_session_transcript(env):
    clock, client = env
    with open(os.path.join(SAMPLES, "api_session.json")) as f:
        steps = json.load(f)["steps"]
    for i, st in enumerate(steps):
        clock.advance(st.get("advance_ms", 0) / 1000)
        resp = client.request(st["method"], st["path"], json=st.get("body"))
        assert resp.status_code == st["expect_status"], (i, resp.text)
        body = resp.json()
        for k, v in st["expect"].items():
            assert body[k] == v, (i, k, body)


def test_conflict_sets_retry_after_header(env):
    clock, client = env
    client.post("/locks/x/acquire", json={"owner": "a", "ttl_ms": 2500})
    r = client.post("/locks/x/acquire", json={"owner": "b", "ttl_ms": 1000})
    assert r.status_code == 409 and r.headers["retry-after"] == "3"


def test_validation_errors(env):
    _, client = env
    assert client.post("/locks/x/acquire", json={"owner": "", "ttl_ms": 10}).status_code == 422
    assert client.post("/locks/x/acquire", json={"owner": "a", "ttl_ms": 0}).status_code == 422
    assert client.get("/kv/k?token=0").status_code == 422


def test_renew_of_lost_lease_is_409(env):
    clock, client = env
    tok = client.post("/locks/x/acquire", json={"owner": "a", "ttl_ms": 100}).json()["token"]
    clock.advance(0.2)
    r = client.post("/locks/x/renew", json={"owner": "a", "token": tok, "ttl_ms": 100})
    assert r.status_code == 409


def test_version_mismatch_is_412_and_audit_lists_ops(env):
    _, client = env
    assert client.put("/kv/k", json={"value": 1}).status_code == 200
    r = client.put("/kv/k", json={"value": 2, "expected_version": 0})
    assert r.status_code == 412
    audit = client.get("/kv/k/audit").json()
    assert [a["accepted"] for a in audit] == [1, 0]
