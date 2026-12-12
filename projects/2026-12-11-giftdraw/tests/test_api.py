import json
import random
import threading

import pytest
from fastapi.testclient import TestClient

from giftdraw.api import create_app
from giftdraw.store import Store


@pytest.fixture()
def env():
    store = Store(":memory:", rng=random.Random(42))
    return TestClient(create_app(store, serve_web=False)), store


def make_exchange(client, people, mode="any"):
    r = client.post("/api/exchanges", json={"name": "Office party", "budget": "€20", "mode": mode})
    assert r.status_code == 201
    ex = r.json()
    org = {"X-Organizer-Token": ex["organizer_token"]}
    tokens = {}
    for name, household in people:
        j = client.post(f"/api/join/{ex['join_code']}", json={"name": name, "household": household})
        assert j.status_code == 201, j.text
        tokens[name] = j.json()
    return ex, org, tokens


def me(client, tok):
    return client.get("/api/me", headers={"X-Participant-Token": tok["token"]})


def collect_pairs(client, tokens):
    return {name: me(client, t).json()["recipient"]["name"] for name, t in tokens.items()}


def assert_valid(pairs, households=None, excluded=()):
    assert sorted(pairs) == sorted(pairs.values())
    assert all(g != r for g, r in pairs.items())
    for g, r in pairs.items():
        assert (g, r) not in set(excluded)
        if households and households.get(g):
            assert households.get(g) != households.get(r)


PEOPLE = [("Asha", "Rao"), ("Vikram", "Rao"), ("Tom", "Becker"), ("Lena", "Becker"), ("Kenji", ""), ("Priya", "")]
HH = dict(PEOPLE)


def test_full_flow_keeps_pairs_private(env):
    client, store = env
    ex, org, tokens = make_exchange(client, PEOPLE)
    eid = ex["exchange_id"]
    ids = {n: t["participant_id"] for n, t in tokens.items()}
    r = client.post(f"/api/exchanges/{eid}/exclusions", headers=org,
                    json={"giver_id": ids["Kenji"], "receiver_id": ids["Priya"], "both_ways": True})
    assert r.status_code == 201 and r.json()["feasibility"]["feasible"]
    client.put("/api/me/wishlist", headers={"X-Participant-Token": tokens["Priya"]["token"]},
               json={"wishlist": "board games, dark chocolate"})

    before = me(client, tokens["Asha"]).json()
    assert before["recipient"] is None and before["exchange"]["status"] == "open"

    d = client.post(f"/api/exchanges/{eid}/draw", headers=org)
    assert d.status_code == 200 and d.json()["method"] in {"rejection", "exact"}

    admin = client.get(f"/api/exchanges/{eid}/admin", headers=org).json()
    assert admin["exchange"]["status"] == "drawn"
    assert not any(p["viewed"] for p in admin["participants"])
    # the organizer view must not reveal any pairing: no recipient names next to givers
    text = json.dumps(admin)
    assert "recipient" not in text and "receiver_name" not in text and "assignment" not in text

    pairs = collect_pairs(client, tokens)
    assert_valid(pairs, HH, {("Kenji", "Priya"), ("Priya", "Kenji")})
    assert pairs == store._assignment_names(eid)
    giver_of_priya = next(g for g, r in pairs.items() if r == "Priya")
    view = me(client, tokens[giver_of_priya]).json()
    assert view["recipient"]["wishlist"] == "board games, dark chocolate"
    admin = client.get(f"/api/exchanges/{eid}/admin", headers=org).json()
    assert all(p["viewed"] for p in admin["participants"])


def test_auth_and_state_errors(env):
    client, _ = env
    ex, org, tokens = make_exchange(client, PEOPLE[:4])
    eid = ex["exchange_id"]
    assert client.get(f"/api/exchanges/{eid}/admin").status_code == 403
    assert client.get(f"/api/exchanges/{eid}/admin", headers={"X-Organizer-Token": "nope"}).status_code == 403
    # a participant token is not an organizer token
    assert client.post(f"/api/exchanges/{eid}/draw",
                       headers={"X-Organizer-Token": tokens["Asha"]["token"]}).status_code == 403
    assert client.get("/api/exchanges/zzz/admin", headers=org).status_code == 404
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/me", headers={"X-Participant-Token": "nope"}).status_code == 401
    dup = client.post(f"/api/join/{ex['join_code']}", json={"name": " asha ", "household": ""})
    assert dup.status_code == 409 and dup.json()["error"] == "name_taken"
    assert client.post("/api/join/badcode", json={"name": "X"}).status_code == 404
    assert client.post(f"/api/exchanges/{eid}/draw", headers=org).status_code == 200
    again = client.post(f"/api/exchanges/{eid}/draw", headers=org)
    assert again.status_code == 409 and again.json()["error"] == "already_drawn"
    assert client.put(f"/api/exchanges/{eid}/mode", headers=org, json={"mode": "cycle"}).status_code == 409
    assert client.delete("/api/me", headers={"X-Participant-Token": tokens["Asha"]["token"]}).status_code == 409


def test_infeasible_draw_explains_who_is_stuck(env):
    client, _ = env
    people = [("Ana", "flat 3"), ("Ben", "flat 3"), ("Cai", "flat 3"), ("Dev", ""), ("Eli", "")]
    ex, org, _ = make_exchange(client, people)
    admin = client.get(f"/api/exchanges/{ex['exchange_id']}/admin", headers=org).json()
    assert admin["feasibility"]["feasible"] is False
    r = client.post(f"/api/exchanges/{ex['exchange_id']}/draw", headers=org)
    assert r.status_code == 422
    body = r.json()
    assert body["error"] == "infeasible"
    assert body["detail"]["givers"] == ["Ana", "Ben", "Cai"] and body["detail"]["receivers"] == ["Dev", "Eli"]
    # fixing the household of one person makes it drawable
    cai = next(p for p in admin["participants"] if p["name"] == "Cai")
    client.put(f"/api/exchanges/{ex['exchange_id']}/participants/{cai['id']}/household",
               headers=org, json={"household": ""})
    assert client.post(f"/api/exchanges/{ex['exchange_id']}/draw", headers=org).status_code == 200


@pytest.mark.parametrize("mode", ["any", "cycle"])
def test_withdrawal_after_draw_repairs_with_few_changes(env, mode):
    client, store = env
    people = [(f"P{i}", f"h{i % 3}") for i in range(9)]
    ex, org, tokens = make_exchange(client, people, mode)
    eid = ex["exchange_id"]
    client.post(f"/api/exchanges/{eid}/draw", headers=org)
    before = store._assignment_names(eid)
    for name in list(tokens)[:2]:
        assert me(client, tokens[name]).status_code == 200
    leaving = "P4"
    r = client.post(f"/api/exchanges/{eid}/participants/{tokens[leaving]['participant_id']}/withdraw", headers=org)
    assert r.status_code == 200, r.text
    after = store._assignment_names(eid)
    assert leaving not in after and leaving not in after.values()
    assert_valid(after, dict(people))
    changed = [g for g in after if before[g] != after[g]]
    assert r.json()["changed"] == len(changed) >= 1
    giver_of_leaver = next(g for g, rec in before.items() if rec == leaving)
    assert giver_of_leaver in changed
    if r.json()["method"] == "min_change":
        assert len(changed) <= 3  # 1 or 2 (any mode), 1 or 3 (cycle mode)
    if mode == "cycle":
        # still one loop
        cur, seen = "P0", set()
        while cur not in seen:
            seen.add(cur)
            cur = after[cur]
        assert len(seen) == len(after)
    view = me(client, tokens[giver_of_leaver]).json()
    assert view["recipient"]["changed"] is True
    assert me(client, tokens[leaving]).status_code == 401


def test_late_joiner_changes_exactly_one_existing_giver(env):
    client, store = env
    ex, org, tokens = make_exchange(client, PEOPLE)
    eid = ex["exchange_id"]
    client.post(f"/api/exchanges/{eid}/draw", headers=org)
    before = store._assignment_names(eid)
    j = client.post(f"/api/join/{ex['join_code']}", json={"name": "Zoe", "household": ""})
    assert j.status_code == 201 and j.json()["late_join_method"] == "splice"
    after = store._assignment_names(eid)
    assert_valid(after, HH)
    assert sum(1 for g in before if before[g] != after[g]) == 1
    assert me(client, j.json()).json()["recipient"] is not None
    events = client.get(f"/api/exchanges/{eid}/admin", headers=org).json()["events"]
    assert events[-1]["kind"] == "late_join" and events[-1]["changed"] == 1


def test_leave_and_withdraw_before_draw_remove_exclusions(env):
    client, _ = env
    ex, org, tokens = make_exchange(client, PEOPLE[:4])
    eid = ex["exchange_id"]
    ids = {n: t["participant_id"] for n, t in tokens.items()}
    client.post(f"/api/exchanges/{eid}/exclusions", headers=org,
                json={"giver_id": ids["Asha"], "receiver_id": ids["Tom"]})
    assert client.delete("/api/me", headers={"X-Participant-Token": tokens["Tom"]["token"]}).status_code == 200
    admin = client.get(f"/api/exchanges/{eid}/admin", headers=org).json()
    assert admin["exclusions"] == [] and len(admin["participants"]) == 3
    # Tom can rejoin under the same name
    assert client.post(f"/api/join/{ex['join_code']}", json={"name": "Tom"}).status_code == 201


def test_validation_errors(env):
    client, _ = env
    assert client.post("/api/exchanges", json={"name": "x", "mode": "ring"}).status_code == 422
    assert client.post("/api/exchanges", json={"name": ""}).status_code == 422
    ex, org, tokens = make_exchange(client, PEOPLE[:3])
    eid = ex["exchange_id"]
    aid = tokens["Asha"]["participant_id"]
    r = client.post(f"/api/exchanges/{eid}/exclusions", headers=org, json={"giver_id": aid, "receiver_id": aid})
    assert r.status_code == 422
    r = client.post(f"/api/exchanges/{eid}/exclusions", headers=org, json={"giver_id": aid, "receiver_id": 99999})
    assert r.status_code == 404
    long = client.put("/api/me/wishlist", headers={"X-Participant-Token": tokens["Asha"]["token"]},
                      json={"wishlist": "x" * 2001})
    assert long.status_code == 422
    assert client.post(f"/api/join/{ex['join_code']}", json={"name": "   "}).status_code == 422


def test_concurrent_draws_produce_exactly_one_draw(tmp_path):
    store = Store(str(tmp_path / "g.db"), rng=random.Random(1))
    client = TestClient(create_app(store, serve_web=False))
    ex, org, _ = make_exchange(client, [(f"P{i}", "") for i in range(12)])
    results = []
    barrier = threading.Barrier(8)

    def go():
        barrier.wait()
        results.append(client.post(f"/api/exchanges/{ex['exchange_id']}/draw", headers=org).status_code)

    threads = [threading.Thread(target=go) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [200] + [409] * 7
    assert len(store._assignment_names(ex["exchange_id"])) == 12


def test_security_headers_and_no_store_on_api(env):
    client, _ = env
    r = client.post("/api/exchanges", json={"name": "Headers"})
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["Referrer-Policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in r.headers["Content-Security-Policy"]
    assert r.headers["Cache-Control"] == "no-store"
    # error responses carry them too
    bad = client.get("/api/me")
    assert bad.status_code == 401 and bad.headers["X-Frame-Options"] == "DENY"


def test_health_reports_status_and_counts(env):
    client, _ = env
    assert client.get("/api/health").json() == {"status": "ok", "exchanges": 0, "version": "1.0.0"}
    client.post("/api/exchanges", json={"name": "One"})
    assert client.get("/api/health").json()["exchanges"] == 1


def test_household_and_mode_changes_report_feasibility(env):
    client, _ = env
    ex, org, tokens = make_exchange(client, [("Ana", "flat"), ("Ben", "flat"), ("Cai", ""), ("Dev", "")])
    eid = ex["exchange_id"]
    cai = tokens["Cai"]["participant_id"]
    r = client.put(f"/api/exchanges/{eid}/participants/{cai}/household", headers=org, json={"household": "FLAT"})
    body = r.json()
    assert r.status_code == 200 and body["feasibility"]["feasible"] is False
    stuck = body["feasibility"]
    assert set(stuck["givers"]) <= {"Ana", "Ben", "Cai"} and len(stuck["receivers"]) < len(stuck["givers"])
    r = client.put(f"/api/exchanges/{eid}/participants/{cai}/household", headers=org, json={"household": ""})
    assert r.json()["feasibility"]["feasible"] is True
    # Ana/Ben households: 'any' has 4 draws, a single loop has 2
    assert r.json()["feasibility"]["count"] == 4
    m = client.put(f"/api/exchanges/{eid}/mode", headers=org, json={"mode": "cycle"})
    assert m.json()["feasibility"] == {**m.json()["feasibility"], "feasible": True, "count": 2}
