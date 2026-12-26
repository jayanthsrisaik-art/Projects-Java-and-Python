import copy
import json

import pytest

from preflight.expr import PolicyError
from preflight.policy import load_policy


def base():
    return {
        "name": "t",
        "facts": [{"from_tool": "lookup", "fact": "item", "fields": {"id": "result.id", "n": "result.n"}}],
        "tools": {
            "lookup": {"args": {"id": "str"}},
            "use": {"args": {"id": "str", "n": "int"}, "rules": [
                {"id": "known", "require": "item", "where": {"id": "args.id"}, "bind": "item"},
                {"id": "cap", "check": "args.n <= item.n"},
            ]},
        },
    }


def test_support_policy_loads(policy):
    assert set(policy.tools) == {"get_order", "verify_identity", "refund_payment", "cancel_order",
                                 "issue_store_credit"}
    stateless = {r.id for t in policy.tools.values() for r in t.rules if r.stateless}
    assert stateless == {"amount-positive", "credit-range"}
    assert policy.producers("verified") == {"verify_identity"}


def test_loading_does_not_mutate_input():
    raw = base()
    snapshot = copy.deepcopy(raw)
    load_policy(raw)
    assert raw == snapshot


@pytest.mark.parametrize("mutate, msg", [
    (lambda p: p["tools"]["use"]["rules"].__setitem__(0, {"id": "known", "require": "nope"}), "unknown fact"),
    (lambda p: p["tools"]["use"]["rules"][0]["where"].update(colour="args.id"), "no field"),
    (lambda p: p["tools"]["use"]["rules"].reverse(), "unknown name"),
    (lambda p: p["tools"]["use"]["rules"][1].update(id="known"), "duplicate"),
    (lambda p: p["tools"]["use"]["args"].update(n="float"), "unknown type"),
    (lambda p: p["tools"]["use"]["rules"][0].update(within=0), "within"),
    (lambda p: p["tools"]["use"]["rules"][1].update(where={}), "only for require"),
    (lambda p: p["tools"]["use"]["rules"][1].update(check="args.n <= sum('item', 'size')"), "no field"),
    (lambda p: p["tools"]["use"]["rules"][0].update(bind="args"), "bind"),
    (lambda p: p.update(extra=1), "unknown key"),
    (lambda p: p["facts"][0].update(from_tool="ghost"), "not a declared tool"),
    (lambda p: p["facts"][0]["fields"].update(x="sum('item', 'n')"), "unknown name|aggregates"),
    (lambda p: p.update(default="maybe"), "default"),
    (lambda p: p["tools"]["use"]["rules"][1].update(forbid="item"), "exactly one"),
])
def test_invalid_policies_are_rejected(mutate, msg):
    raw = base()
    mutate(raw)
    with pytest.raises(PolicyError, match=msg):
        load_policy(raw)


def test_load_from_file(tmp_path):
    f = tmp_path / "p.json"
    f.write_text(json.dumps(base()))
    assert load_policy(f).name == "t"
