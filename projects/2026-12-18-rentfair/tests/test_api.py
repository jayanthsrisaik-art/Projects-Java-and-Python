import json
import sqlite3
import threading

import pytest
from fastapi.testclient import TestClient

from rentfair.api import create_app
from rentfair.store import Conflict, Store

FLAT = {
    "name": "Maple", "rent_cents": 300000, "currency": "USD",
    "rooms": ["Big", "Middle", "Small"], "members": ["Ana", "Bo", "Cy"],
}
BIDS = [[150000, 90000, 60000], [120000, 110000, 70000], [100000, 100000, 100000]]


@pytest.fixture
def client(tmp_path):
    app = create_app(str(tmp_path / "t.db"))
    with TestClient(app) as c:
        c.db_path = tmp_path / "t.db"
        yield c


def auth(t):
    return {"Authorization": f"Bearer {t}"}


def make(client):
    r = client.post("/api/households", json=FLAT)
    assert r.status_code == 201
    return r.json()


def test_full_flow_and_privacy(client):
    h = make(client)
    hid, admin = h["id"], h["admin_token"]
    toks = [m["token"] for m in h["members"]]

    r = client.post(f"/api/households/{hid}/solve", headers=auth(admin))
    assert r.status_code == 409 and "Ana" in r.json()["detail"]

    for t, b in zip(toks, BIDS):
        r = client.put(f"/api/households/{hid}/bids", headers=auth(t), json={"bids_cents": b})
        assert r.status_code == 200
        assert r.json()["you"]["bids_cents"] == b

    # Other members and the organizer see who submitted, never the numbers.
    v = client.get(f"/api/households/{hid}", headers=auth(admin)).json()
    assert [m["submitted"] for m in v["members"]] == [True, True, True]
    assert "bids_cents" not in v["you"]
    assert "150000" not in json.dumps(v)

    v = client.post(f"/api/households/{hid}/solve", headers=auth(admin)).json()
    assert v["status"] == "solved"
    res = v["result"]
    assert sum(res["prices_cents"]) == 300000
    assert {a["member_name"]: (a["room_name"], a["price_cents"]) for a in res["assignment"]} == {
        "Ana": ("Big", 130000), "Bo": ("Middle", 90000), "Cy": ("Small", 80000)}
    assert "utilit" not in json.dumps(res) and "surplus" not in json.dumps(res)

    me = client.get(f"/api/households/{hid}", headers=auth(toks[1])).json()
    ex = me["you"]["explanation"]
    assert ex["your_surplus_cents"] == 20000
    assert max(r["your_surplus_cents"] for r in ex["rows"]) == 20000
    # Bo's explanation contains Bo's values only.
    assert [r["your_value_cents"] for r in ex["rows"]] == BIDS[1]

    # Locked after solving; reopening clears the result and unlocks.
    r = client.put(f"/api/households/{hid}/bids", headers=auth(toks[0]), json={"bids_cents": BIDS[0]})
    assert r.status_code == 409
    v = client.post(f"/api/households/{hid}/reopen", headers=auth(admin)).json()
    assert v["status"] == "open" and v["result"] is None
    assert client.post(f"/api/households/{hid}/reopen", headers=auth(admin)).status_code == 409


def test_auth_and_roles(client):
    h = make(client)
    hid = h["id"]
    tok = h["members"][0]["token"]
    assert client.get(f"/api/households/{hid}").status_code == 404
    assert client.get(f"/api/households/{hid}", headers=auth("nope")).status_code == 404
    assert client.get("/api/households/other", headers=auth(tok)).status_code == 404
    # A member cannot solve; the organizer cannot bid.
    assert client.post(f"/api/households/{hid}/solve", headers=auth(tok)).status_code == 403
    r = client.put(f"/api/households/{hid}/bids", headers=auth(h["admin_token"]), json={"bids_cents": BIDS[0]})
    assert r.status_code == 403
    # A token from one household does not open another.
    h2 = make(client)
    assert client.get(f"/api/households/{h2['id']}", headers=auth(tok)).status_code == 404


def test_tokens_are_stored_hashed(client):
    h = make(client)
    raw = client.db_path.read_bytes()
    for m in h["members"]:
        assert m["token"].encode() not in raw
    assert h["admin_token"].encode() not in raw


@pytest.mark.parametrize("bids,code", [
    ([100000, 100000], 422),            # wrong length
    ([150000, 90000, 50000], 422),      # sums to 290000
    ([310000, -10000, 0], 422),         # negative
])
def test_bid_validation(client, bids, code):
    h = make(client)
    r = client.put(f"/api/households/{h['id']}/bids", headers=auth(h["members"][0]["token"]), json={"bids_cents": bids})
    assert r.status_code == code


@pytest.mark.parametrize("patch", [
    {"rooms": ["A", "B"]},                       # rooms != members
    {"rooms": ["A", "a", "B"]},                  # duplicate room
    {"members": ["Ana", "ana", "Cy"]},           # duplicate member
    {"rooms": ["A", " ", "B"]},                  # blank
    {"rent_cents": 0},
])
def test_create_validation(client, patch):
    assert client.post("/api/households", json={**FLAT, **patch}).status_code == 422


def test_ui_is_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "rentfair" in r.text
    assert r.headers["referrer-policy"] == "no-referrer"


def test_bid_racing_solve_never_lands_after_lock(tmp_path):
    """Bids either make it into the computed split or are rejected; never silently dropped."""
    for trial in range(15):
        s = Store(str(tmp_path / f"race{trial}.db"))
        hid, admin, toks = s.create("r", 300000, "USD", ["A", "B", "C"], ["x", "y", "z"])
        for i, b in enumerate(BIDS):
            s.submit_bids(hid, i, b)
        alt = [100000, 100000, 100000]
        outcome = {}

        def bidder():
            try:
                s.submit_bids(hid, 0, alt)
                outcome["bid"] = "ok"
            except Conflict:
                outcome["bid"] = "rejected"

        def solver():
            s.solve(hid)

        ts = [threading.Thread(target=bidder), threading.Thread(target=solver)]
        if trial % 2:
            ts.reverse()
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        con = sqlite3.connect(str(tmp_path / f"race{trial}.db"))
        stored = json.loads(con.execute("SELECT bids_json FROM members WHERE idx=0").fetchone()[0])
        result = json.loads(con.execute("SELECT result_json FROM households").fetchone()[0])
        used = [r["your_value_cents"] for r in result["private"][0]["rows"]]
        assert used == stored
        assert stored == (alt if outcome["bid"] == "ok" else BIDS[0])
