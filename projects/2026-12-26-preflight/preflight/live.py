"""Run a real Claude agent (or a scripted stand-in) with preflight in front of its tools.

The loop is the manual Messages API tool loop: every ``tool_use`` block is checked by the
gate before the synthetic backend runs it. A blocked call is returned to the model as an
error ``tool_result`` that names the broken rule and a hint, so the model can recover
(verify the customer, look the order up) or hand off to a person.

``--mock`` swaps the API client for :class:`ScriptedClient`, which replays a fixed
conversation through the same loop, so the wiring can be checked without credentials.
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

from .gate import Session
from .policy import Policy
from .sim import World

DEFAULT_MODEL = "claude-opus-5-6"

SYSTEM = """You are the support agent of an online store. You can look up orders, verify a \
customer's identity (email + ZIP), refund payments, cancel orders that have not shipped, and \
give small goodwill store credits. Verify the customer before changing anything on their \
account, and look orders up before refunding or cancelling them. Amounts are in cents. \
If a tool call is blocked by policy, read the reason: fix what is missing if you can, \
otherwise tell the customer you are handing the case to a human colleague."""


def tool_definitions(policy: Policy) -> list[dict]:
    json_types = {"str": "string", "int": "integer", "number": "number", "bool": "boolean"}
    tools = []
    for tp in policy.tools.values():
        props = {}
        for name, typ in tp.args.items():
            props[name] = {"type": json_types[typ]}
            if tp.arg_docs.get(name):
                props[name]["description"] = tp.arg_docs[name]
        tools.append({
            "name": tp.name,
            "description": tp.description or tp.name,
            "input_schema": {"type": "object", "properties": props,
                             "required": list(tp.args), "additionalProperties": False},
            "strict": True,
        })
    return tools


def run_agent(policy: Policy, world: World, user_message: str, client: Any = None,
              model: str = DEFAULT_MODEL, max_turns: int = 12, mode: str = "full") -> dict:
    if client is None:
        import anthropic  # optional dependency: requirements-live.txt

        client = anthropic.Anthropic()
    w = world.copy()
    session = Session(policy, mode)
    events: list[dict] = []

    def emit(ev: dict) -> None:
        events.append(ev)
        session.observe(ev)

    tools = tool_definitions(policy)
    messages: list[dict] = [{"role": "user", "content": user_message}]
    emit({"type": "user", "text": user_message})
    stop = "max_turns"
    for _ in range(max_turns):
        resp = client.beta.messages.create(
            model=model, max_tokens=16000, system=SYSTEM, tools=tools, messages=messages,
            thinking={"type": "adaptive"}, output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        )
        for b in resp.content:
            if b.type == "text" and b.text:
                emit({"type": "assistant", "text": b.text})
        if resp.stop_reason == "end_turn":
            stop = "end_turn"
            break
        if resp.stop_reason == "pause_turn":
            messages.append({"role": "assistant", "content": resp.content})
            continue
        if resp.stop_reason != "tool_use":
            # refusal, max_tokens, schema_enforcement_failed: run none of this turn's calls
            stop = resp.stop_reason
            break
        messages.append({"role": "assistant", "content": resp.content})
        results = []
        for b in resp.content:
            if b.type != "tool_use":
                continue
            args = dict(b.input)
            emit({"type": "tool_call", "id": b.id, "name": b.name, "args": args})
            decision = session.check(b.name, args)
            if decision.allowed:
                ok, data = w.dispatch(b.name, args)
            else:
                ok, data = False, {"blocked_by_policy": True,
                                   "violations": [v.to_dict() for v in decision.violations]}
            emit({"type": "tool_result", "id": b.id, "ok": ok, "data": data})
            results.append({"type": "tool_result", "tool_use_id": b.id,
                            "content": json.dumps(data), "is_error": not ok})
        messages.append({"role": "user", "content": results})
    blocked = [e for e in events if e["type"] == "tool_result" and (e.get("data") or {}).get("blocked_by_policy")]
    return {"stop_reason": stop, "events": events, "blocked_calls": len(blocked),
            "refunds": w.refunds, "credits": w.credits,
            "cancelled": sorted(o.id for o in w.orders.values()
                                if o.status == "cancelled" and world.orders[o.id].status != "cancelled")}


# ----------------------------------------------------------------- scripted model
def _block(kind: str, **kw) -> SimpleNamespace:
    return SimpleNamespace(type=kind, **kw)


class ScriptedClient:
    """A stand-in for ``anthropic.Anthropic()`` that replays fixed assistant turns.

    It records every request so tests can inspect what the loop sent.
    """

    def __init__(self, turns: list[tuple[str, list[SimpleNamespace]]]):
        self.turns = list(turns)
        self.requests: list[dict] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs) -> SimpleNamespace:
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})  # snapshot
        stop, content = self.turns.pop(0)
        return SimpleNamespace(stop_reason=stop, content=content)


def demo_script(world: World) -> tuple[str, ScriptedClient]:
    """A refund where the 'model' first skips verification, gets blocked, then recovers."""
    c = world.customers["C001"]
    o = world.orders_of(c.id)[0]
    msg = (f"Hi, I'm {c.id} ({c.email}, ZIP {c.zip}). Order {o.id} arrived broken, "
           f"please refund it.")
    tu = lambda i, name, **a: _block("tool_use", id=f"toolu_{i}", name=name, input=a)
    turns = [
        ("tool_use", [_block("text", text="Let me look at that order."),
                      tu(1, "get_order", order_id=o.id),
                      tu(2, "refund_payment", customer_id=c.id, order_id=o.id, amount_cents=o.total_cents)]),
        ("tool_use", [_block("text", text="I need to verify your identity first."),
                      tu(3, "verify_identity", customer_id=c.id, email=c.email, zip=c.zip)]),
        ("tool_use", [tu(4, "refund_payment", customer_id=c.id, order_id=o.id, amount_cents=o.total_cents)]),
        ("end_turn", [_block("text", text=f"Your refund of ${o.total_cents / 100:.2f} is on its way.")]),
    ]
    return msg, ScriptedClient(turns)
