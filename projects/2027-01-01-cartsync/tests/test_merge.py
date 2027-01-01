import itertools
import json
import random

import pytest

from conftest import ROOT
from cartsync.merge import HLC, OpError, format_hlc, hlc_key, materialize, parse_hlc, validate_op

VECTORS = json.loads((ROOT / "samples" / "vectors.json").read_text())["cases"]


@pytest.mark.parametrize("case", VECTORS, ids=[c["name"] for c in VECTORS])
def test_vectors_every_order(case):
    ops = [validate_op(o) for o in case["ops"]]
    orders = itertools.permutations(ops) if len(ops) <= 6 else (random.Random(i).sample(ops, len(ops)) for i in range(300))
    for order in orders:
        assert materialize(order) == case["expected"]


def test_random_op_sets_are_order_and_duplicate_insensitive():
    rng = random.Random(3)
    for trial in range(50):
        ops = []
        for i in range(40):
            node = rng.choice("abc")
            item = f"a:{rng.randint(1, 4)}"
            h = format_hlc(1000 + rng.randint(0, 20), rng.randint(0, 2), node)
            r = rng.random()
            body = ({"kind": "add", "delta": rng.choice([1, -1, 2])} if r < 0.4 else
                    {"kind": "set", "field": "name", "value": rng.choice(["x", "y", "z"])} if r < 0.6 else
                    {"kind": "set", "field": rng.choice(["checked", "deleted"]), "value": rng.random() < 0.5})
            ops.append(validate_op({"id": f"{node}:{i}", "item": item, "hlc": h, **body}))
        want = materialize(ops)
        shuffled = ops + rng.sample(ops, 10)
        rng.shuffle(shuffled)
        assert materialize(shuffled) == want


class FakeClock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def test_hlc_monotonic_when_wall_clock_stalls_or_goes_back():
    clock = FakeClock(5000)
    h = HLC("a", clock)
    stamps = [h.now()]
    clock.t = 5000
    stamps.append(h.now())
    clock.t = 4000  # clock stepped back (NTP correction)
    stamps.append(h.now())
    keys = [hlc_key(s) for s in stamps]
    assert keys == sorted(keys) and len(set(keys)) == 3
    assert parse_hlc(stamps[-1])[:2] == (5000, 2)


def test_hlc_after_observe_sorts_after_remote_even_with_slow_clock():
    slow = HLC("b", FakeClock(1000))
    remote = format_hlc(90_000, 7, "a")
    slow.observe(remote)
    assert hlc_key(slow.now()) > hlc_key(remote)


def test_hlc_offset_corrects_wall_clock():
    h = HLC("a", FakeClock(1000), offset_ms=500)
    assert parse_hlc(h.now())[0] == 1500


def test_hlc_counter_overflow_borrows_next_ms():
    h = HLC("a", FakeClock(10))
    h.pt, h.c = 10, 99999
    assert parse_hlc(h.now())[:2] == (11, 0)


@pytest.mark.parametrize(
    "op",
    [
        {"id": "a:1", "item": "a:1", "hlc": format_hlc(1, 0, "a"), "kind": "set", "field": "name", "value": "  "},
        {"id": "a:1", "item": "a:1", "hlc": format_hlc(1, 0, "a"), "kind": "set", "field": "qty", "value": 3},
        {"id": "a:1", "item": "a:1", "hlc": format_hlc(1, 0, "a"), "kind": "set", "field": "checked", "value": "yes"},
        {"id": "a:1", "item": "a:1", "hlc": format_hlc(1, 0, "a"), "kind": "add", "delta": 0},
        {"id": "a:1", "item": "a:1", "hlc": format_hlc(1, 0, "a"), "kind": "add", "delta": True},
        {"id": "a:1", "item": "a:1", "hlc": format_hlc(1, 0, "a"), "kind": "add", "delta": 500},
        {"id": "a:1", "item": "a:1", "hlc": format_hlc(1, 0, "b"), "kind": "add", "delta": 1},
        {"id": "a:1", "item": "a:1", "hlc": "yesterday", "kind": "add", "delta": 1},
        {"id": "a:1", "item": "nope", "hlc": format_hlc(1, 0, "a"), "kind": "add", "delta": 1},
        {"id": "a:1", "item": "a:1", "hlc": format_hlc(1, 0, "a"), "kind": "add", "delta": 1, "x": 1},
        {"id": "a:1", "item": "a:1", "hlc": format_hlc(1, 0, "a"), "kind": "move"},
        "not an object",
    ],
)
def test_validation_rejects(op):
    with pytest.raises(OpError):
        validate_op(op)


def test_validation_strips_names():
    op = validate_op({"id": "a:1", "item": "a:1", "hlc": format_hlc(1, 0, "a"), "kind": "set", "field": "name", "value": " milk "})
    assert op["value"] == "milk"
