import json
import random

import pytest

from eval.datasets import make_hosts, make_orders, make_tickets
from toolslim.compact import STRATEGIES, TRUNC_MARKER, head, head_noted, slim, truncate
from toolslim.query import matches
from toolslim.tokens import count_tokens, dumps


@pytest.fixture(scope="module")
def orders():
    return make_orders(random.Random(7), 250)


def test_small_results_pass_through_unchanged():
    obj = {"items": [{"id": 1, "v": "a"}, {"id": 2, "v": "b"}]}
    for name, fn in STRATEGIES.items():
        assert fn(obj, "anything", 1000) == dumps(obj), name


@pytest.mark.parametrize("make", [make_orders, make_tickets, make_hosts])
@pytest.mark.parametrize("budget", [120, 300, 800, 2000])
def test_every_strategy_respects_budget(make, budget):
    rng = random.Random(budget)
    obj = make(rng, 150)
    for name, fn in STRATEGIES.items():
        if name == "full":
            continue
        out = fn(obj, "How many shipped orders for customer Acme Foods?", budget)
        assert count_tokens(out) <= budget, name


@pytest.mark.parametrize("budget", [200, 500, 1000, 3000])
def test_toolslim_output_is_always_valid_json(orders, budget):
    for q in ["", "What is the status of ORD-1?", "total amount of refunded orders from the web channel"]:
        json.loads(slim(orders, q, budget))


def test_match_block_is_exact_over_all_records(orders):
    recs = orders["data"]["orders"]
    cust = recs[0]["customer"]
    q = f"What is the total amount of shipped orders for customer {cust}?"
    env = json.loads(slim(orders, q, 600))["data"]["orders"]
    want = [r for r in recs if r["customer"] == cust and r["status"] == "shipped"]
    m = env["match"]
    assert m["filter"] == {"customer": [cust], "status": ["shipped"]}
    assert m["total"] == len(want)
    assert m["sum"]["amount"] == pytest.approx(round(sum(r["amount"] for r in want), 2))
    top = max(want, key=lambda r: r["amount"])
    assert m["max"]["amount"]["id"] == top["order_id"]
    assert env["stats"]["count"] == len(recs)


def test_counts_in_envelope_are_consistent(orders):
    env = json.loads(slim(orders, "orders from the web channel", 1500))["data"]["orders"]
    meta = env["_toolslim"]
    assert meta["shown"] == len(env["items"])
    assert meta["omitted"] == meta["total"] - meta["shown"]
    flt = {k: set(v) for k, v in env["match"]["filter"].items()}
    assert env["match"]["shown"] == sum(matches(r, flt) for r in env["items"])
    # matched records come first
    assert all(r["channel"] == "web" for r in env["items"][: env["match"]["shown"]])


def test_pinned_record_is_kept_whole_and_text_dropped_elsewhere(orders):
    target = orders["data"]["orders"][200]
    env = json.loads(slim(orders, f"anything odd about {target['order_id']}?", 700))["data"]["orders"]
    first = env["items"][0]
    assert first == target
    assert all("note" not in r and "lines" not in r for r in env["items"][1:])


def test_mentioned_text_field_is_kept(orders):
    env = json.loads(slim(orders, "show the note of each paid order", 1500))["data"]["orders"]
    assert all("note" in r for r in env["items"])


def test_metadata_outside_arrays_is_preserved(orders):
    out = json.loads(slim(orders, "", 500))
    assert out["request_id"] == orders["request_id"] and out["page"] == 1


def test_multiple_arrays_and_root_list():
    rng = random.Random(3)
    obj = {"orders": make_orders(rng, 80)["data"]["orders"], "hosts": make_hosts(rng, 40)["items"]}
    out = json.loads(slim(obj, "db hosts", 900))
    assert "_toolslim" in out["orders"] and "_toolslim" in out["hosts"]
    root = make_tickets(rng, 100)["results"]
    env = json.loads(slim(root, "urgent tickets", 600))
    assert env["_toolslim"]["total"] == 100


def test_non_record_json_falls_back_without_breaking_budget():
    obj = {"log": "x " * 5000, "values": list(range(3000))}
    out = slim(obj, "", 300)
    assert count_tokens(out) <= 300


def test_truncate_marks_the_cut(orders):
    out = truncate(orders, "", 300)
    assert out.endswith(TRUNC_MARKER) and count_tokens(out) <= 300


def test_head_is_silent_and_head_noted_records_omissions(orders):
    silent = json.loads(head(orders, "", 800))
    noted = json.loads(head_noted(orders, "", 800))
    assert len(silent["data"]["orders"]) < 250 and "orders__omitted" not in silent["data"]
    assert noted["data"]["orders__omitted"] == 250 - len(noted["data"]["orders"])
    assert silent["data"]["orders"] == orders["data"]["orders"][: len(silent["data"]["orders"])]


def test_ablations_drop_their_component(orders):
    q = "total amount of refunded orders from the web channel"
    assert "match" not in json.loads(STRATEGIES["toolslim-no-match"](orders, q, 800))["data"]["orders"]
    env = json.loads(STRATEGIES["toolslim-no-stats"](orders, q, 800))["data"]["orders"]
    assert "stats" not in env and "sum" not in env["match"]
    env = json.loads(STRATEGIES["toolslim-no-projection"](orders, q, 3000))["data"]["orders"]
    assert all("note" in r for r in env["items"])
