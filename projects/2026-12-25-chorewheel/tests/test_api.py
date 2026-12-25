from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from chorewheel.api import create_app

TODAY = date(2026, 12, 25)


class Clock:
    def __init__(self, day):
        self.day = day

    def __call__(self):
        return self.day


@pytest.fixture
def env(tmp_path):
    clock = Clock(TODAY)
    c = TestClient(create_app(str(tmp_path / "t.db"), clock=clock, horizon=7, stickiness=15))
    ids = {}
    for name, share in [("Ana", 1), ("Ben", 1), ("Eli", 0.5)]:
        ids[name] = c.post("/api/members", json={"name": name, "share": share}).json()["id"]
    ids["cook"] = c.post("/api/chores", json={"name": "cook", "minutes": 45, "every_days": 1,
                                              "start": "2026-12-20", "excluded": [ids["Eli"]]}).json()["id"]
    ids["dishes"] = c.post("/api/chores", json={"name": "dishes", "minutes": 20, "every_days": 1,
                                                "start": "2026-12-20"}).json()["id"]
    return c, clock, ids


def plan_for(state, chore_id, day):
    return next(p for p in state["plan"] if p["chore_id"] == chore_id and p["day"] == day.isoformat())


def balances(state):
    return {m["name"]: m["balance"] for m in state["members"]}


def test_state_has_plan_and_zero_balances(env):
    c, _, ids = env
    s = c.get("/api/state").json()
    assert s["today"] == "2026-12-25"
    assert len(s["plan"]) == 14
    assert all(p["assignee"] != ids["Eli"] for p in s["plan"] if p["chore_id"] == ids["cook"])
    assert set(balances(s).values()) == {0}
    assert len(s["overdue"]) == 10  # Dec 20-24, two chores a day, nothing settled
    assert sum(m["projected"] for m in s["members"]) == pytest.approx(0, abs=0.2)


def test_done_credits_planned_assignee_and_ledger_sums_to_zero(env):
    c, _, ids = env
    s = c.get("/api/state").json()
    who = plan_for(s, ids["cook"], TODAY)["assignee"]
    r = c.post("/api/done", json={"chore_id": ids["cook"], "day": TODAY.isoformat()})
    assert r.status_code == 200 and r.json()["done_by"] == who
    s = c.get("/api/state").json()
    b = {m["id"]: m["balance"] for m in s["members"]}
    assert b[who] == 22.5 and b[ids["Eli"]] == 0
    assert sum(b.values()) == pytest.approx(0)
    assert all(not (p["chore_id"] == ids["cook"] and p["day"] == TODAY.isoformat()) for p in s["plan"])
    assert s["done_today"][0]["done_by"] == who


def test_cover_by_someone_else_and_duplicate_and_undo(env):
    c, _, ids = env
    c.get("/api/state")
    body = {"chore_id": ids["dishes"], "day": TODAY.isoformat(), "done_by": ids["Eli"]}
    assert c.post("/api/done", json=body).status_code == 200
    assert c.post("/api/done", json=body).status_code == 409
    assert balances(c.get("/api/state").json())["Eli"] == 16.0  # 20 - 20*0.5/2.5
    assert c.delete(f"/api/records/{ids['dishes']}/{TODAY.isoformat()}").status_code == 200
    assert balances(c.get("/api/state").json())["Eli"] == 0


def test_validation_errors(env):
    c, _, ids = env
    future = (TODAY + timedelta(1)).isoformat()
    assert c.post("/api/done", json={"chore_id": ids["cook"], "day": future}).status_code == 422
    assert c.post("/api/done", json={"chore_id": 999, "day": TODAY.isoformat()}).status_code == 404
    assert c.post("/api/done", json={"chore_id": ids["cook"], "day": "2026-12-19"}).status_code == 422
    # past day never shown in a plan: must say who did it
    assert c.post("/api/done", json={"chore_id": ids["cook"], "day": "2026-12-20"}).status_code == 422
    assert c.post("/api/done", json={"chore_id": ids["cook"], "day": "2026-12-20",
                                     "done_by": ids["Ana"]}).status_code == 200
    assert c.post("/api/members", json={"name": "Ana"}).status_code == 409
    assert c.post("/api/members", json={"name": "Zed", "share": 0}).status_code == 422
    assert c.post("/api/aways", json={"member_id": ids["Ana"], "start": "2026-12-28",
                                      "end": "2026-12-27"}).status_code == 422
    assert c.delete(f"/api/chores/{ids['cook']}").status_code == 409  # has history


def test_skip_removes_occurrence_without_credit(env):
    c, _, ids = env
    c.get("/api/state")
    assert c.post("/api/skip", json={"chore_id": ids["cook"], "day": TODAY.isoformat()}).status_code == 200
    s = c.get("/api/state").json()
    assert set(balances(s).values()) == {0}
    assert s["done_today"][0]["status"] == "skipped"


def test_swap_flow_pins_and_rebalances(env):
    c, _, ids = env
    s = c.get("/api/state").json()
    day = TODAY + timedelta(2)
    frm = plan_for(s, ids["dishes"], day)["assignee"]
    to = next(i for i in (ids["Ana"], ids["Ben"], ids["Eli"]) if i != frm)
    r = c.post("/api/swaps", json={"chore_id": ids["dishes"], "day": day.isoformat(), "to_member": to})
    assert r.status_code == 201 and r.json()["from_member"] == frm
    sid = r.json()["id"]
    assert c.get("/api/state").json()["swaps"][0]["id"] == sid
    assert c.post(f"/api/swaps/{sid}/accept").status_code == 200
    assert c.post(f"/api/swaps/{sid}/accept").status_code == 409
    s = c.get("/api/state").json()
    p = plan_for(s, ids["dishes"], day)
    assert p["assignee"] == to and p["pinned"]
    assert s["swaps"] == []
    # projected balances still within one chore length of zero: later plan compensates
    assert max(abs(m["projected"]) for m in s["members"]) <= 45


def test_swap_to_ineligible_member_is_rejected(env):
    c, _, ids = env
    s = c.get("/api/state").json()
    frm = plan_for(s, ids["cook"], TODAY)["assignee"]
    assert c.post("/api/swaps", json={"chore_id": ids["cook"], "day": TODAY.isoformat(),
                                      "to_member": ids["Eli"]}).status_code == 409
    assert c.post("/api/swaps", json={"chore_id": ids["cook"], "day": TODAY.isoformat(),
                                      "to_member": frm}).status_code == 422


def test_trip_drops_conflicting_pin_and_receiver_cannot_accept_while_away(env):
    c, _, ids = env
    s = c.get("/api/state").json()
    day = TODAY + timedelta(3)
    frm = plan_for(s, ids["dishes"], day)["assignee"]
    to = next(i for i in (ids["Ana"], ids["Ben"]) if i != frm)
    sid = c.post("/api/swaps", json={"chore_id": ids["dishes"], "day": day.isoformat(), "to_member": to}).json()["id"]
    c.post("/api/aways", json={"member_id": to, "start": day.isoformat(), "end": day.isoformat()})
    assert c.post(f"/api/swaps/{sid}/accept").status_code == 409
    s = c.get("/api/state").json()
    assert plan_for(s, ids["dishes"], day)["assignee"] != to


def test_away_member_gets_nothing_during_trip(env):
    c, _, ids = env
    c.post("/api/aways", json={"member_id": ids["Ana"], "start": "2026-12-26", "end": "2026-12-28"})
    s = c.get("/api/state").json()
    for p in s["plan"]:
        if "2026-12-26" <= p["day"] <= "2026-12-28":
            assert p["assignee"] != ids["Ana"]


def test_deactivated_member_leaves_plan(env):
    c, _, ids = env
    assert c.patch(f"/api/members/{ids['Ben']}", json={"active": False}).status_code == 200
    s = c.get("/api/state").json()
    assert all(p["assignee"] != ids["Ben"] for p in s["plan"])


def test_stickiness_avoids_churn_when_nothing_changes(env):
    c, clock, _ = env
    first = {(p["chore_id"], p["day"]): p["assignee"] for p in c.get("/api/state").json()["plan"]}
    second = c.get("/api/state").json()["plan"]
    assert all(not p["changed"] for p in second)
    assert {(p["chore_id"], p["day"]): p["assignee"] for p in second} == first


def test_index_page_served(env):
    c, _, _ = env
    r = c.get("/")
    assert r.status_code == 200 and "chorewheel" in r.text


def test_member_added_later_starts_even_and_leaving_keeps_history(env):
    c, clock, ids = env
    c.get("/api/state")
    c.post("/api/done", json={"chore_id": ids["cook"], "day": TODAY.isoformat(), "done_by": ids["Ana"]})
    clock.day = TODAY + timedelta(1)
    zed = c.post("/api/members", json={"name": "Zed"}).json()["id"]
    s = c.get("/api/state").json()
    assert balances(s)["Zed"] == 0
    before = balances(s)
    assert before["Ben"] == -22.5
    c.patch(f"/api/members/{ids['Ben']}", json={"active": False})
    after = balances(c.get("/api/state").json())
    assert after["Ben"] == -22.5  # leaving does not erase what was owed
    assert sum(after.values()) == pytest.approx(0)
    assert zed
