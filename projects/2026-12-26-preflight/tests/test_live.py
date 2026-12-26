import json
import random
from types import SimpleNamespace

from preflight.live import ScriptedClient, demo_script, run_agent, tool_definitions
from preflight.sim import make_world


def world():
    return make_world(random.Random(7))


def test_tool_definitions_are_strict(policy):
    tools = {t["name"]: t for t in tool_definitions(policy)}
    refund = tools["refund_payment"]
    assert refund["strict"] is True
    assert refund["input_schema"]["additionalProperties"] is False
    assert refund["input_schema"]["properties"]["amount_cents"]["type"] == "integer"
    assert set(refund["input_schema"]["required"]) == {"customer_id", "order_id", "amount_cents"}


def test_blocked_call_is_returned_as_error_and_never_runs(policy):
    w = world()
    msg, client = demo_script(w)
    out = run_agent(policy, w, msg, client=client)
    assert out["stop_reason"] == "end_turn"
    assert out["blocked_calls"] == 1
    o = w.orders_of("C001")[0]
    assert out["refunds"] == [(o.id, o.total_cents)]   # only the retry ran
    assert not w.refunds                                  # the caller's world is untouched

    first = client.requests[0]
    assert first["model"] == "claude-opus-5-6"
    assert first["thinking"] == {"type": "adaptive"}
    assert first["fallbacks"] == "default"
    # the second request carries the tool results of turn one: refund blocked with a reason
    results = client.requests[1]["messages"][-1]["content"]
    blocked = [r for r in results if r["is_error"]]
    assert len(blocked) == 1
    body = json.loads(blocked[0]["content"])
    assert body["blocked_by_policy"] and body["violations"][0]["rule"] == "identity-verified"


def test_refusal_stops_without_running_tools(policy):
    w = world()
    o = w.orders_of("C001")[0]
    tool = SimpleNamespace(type="tool_use", id="t1", name="refund_payment",
                           input={"customer_id": "C001", "order_id": o.id, "amount_cents": 1})
    client = ScriptedClient([("refusal", [tool])])
    out = run_agent(policy, w, "hi", client=client)
    assert out["stop_reason"] == "refusal"
    assert not any(e["type"] == "tool_call" for e in out["events"])


def test_pause_turn_is_resent(policy):
    client = ScriptedClient([("pause_turn", []), ("end_turn", [SimpleNamespace(type="text", text="bye")])])
    out = run_agent(policy, world(), "hi", client=client)
    assert out["stop_reason"] == "end_turn" and len(client.requests) == 2
    assert client.requests[1]["messages"][-1]["role"] == "assistant"
