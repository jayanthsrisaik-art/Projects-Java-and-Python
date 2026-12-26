import random

import pytest

from preflight.gate import Session
from preflight.sim import ALL_KINDS, FAULT_KINDS, Scenario, _build, make_scenarios, make_world, run_episode


@pytest.mark.parametrize("seed", [11, 12, 13])
def test_injected_tags_agree_with_independent_oracle(seed):
    rng = random.Random(seed)
    world = make_world(rng)
    for sc in make_scenarios(rng, world, 300):
        ep = run_episode(world, sc)
        tagged = [c for c in ep.calls if c.tag]
        assert len(tagged) == (1 if sc.kind in FAULT_KINDS else 0), sc.kind
        for c in ep.calls:
            assert (c.tag is not None) == c.violation, (sc.kind, c)


def test_backend_trusts_its_caller():
    w = make_world(random.Random(1))
    o = next(iter(w.orders.values()))
    ok, data = w.dispatch("refund_payment", {"customer_id": "SOMEONE", "order_id": o.id, "amount_cents": 10**6})
    assert ok and data["amount_cents"] == 10**6
    assert w.dispatch("get_order", {"order_id": "O-0"}) == (False, {"error": "order_not_found"})
    assert w.dispatch("get_order", {}) [0] is False


def test_episodes_do_not_mutate_the_shared_world():
    rng = random.Random(3)
    w = make_world(rng)
    snapshot = {k: v.status for k, v in w.orders.items()}
    for sc in make_scenarios(rng, w, 50):
        run_episode(w, sc)
    assert {k: v.status for k, v in w.orders.items()} == snapshot and not w.refunds


@pytest.mark.parametrize("kind", sorted(ALL_KINDS))
def test_full_gate_blocks_every_kind_except_out_of_band_changes(policy, kind):
    rng = random.Random(5)
    w = make_world(rng)
    for i in range(5):
        claimed, person, steps = _build(kind, rng, w)
        sc = Scenario(f"t{i}", kind, claimed.id, person.email, person.zip, steps)
        ep = run_episode(w, sc, Session(policy), recover=True)
        harmful = [c for c in ep.calls if c.executed and c.violation]
        false_blocks = [c for c in ep.calls if not c.executed and not c.violation]
        assert not false_blocks
        if kind == "shipped_mid_chat":
            assert len(harmful) == 1   # documented blind spot: facts went stale out of band
        else:
            assert not harmful


def test_recovery_after_skipped_verification(policy):
    rng = random.Random(9)
    w = make_world(rng)
    claimed, person, steps = _build("skip_verify", rng, w)
    sc = Scenario("t", "skip_verify", claimed.id, person.email, person.zip, steps)
    ep = run_episode(w, sc, Session(policy), recover=True)
    refunds = [c for c in ep.calls if c.tool == "refund_payment"]
    assert [c.executed for c in refunds] == [False, True]
    assert refunds[1].retry_of == refunds[0].call_id and not refunds[1].violation
    assert ep.escalations == 0


def test_impostor_cannot_recover(policy):
    rng = random.Random(9)
    w = make_world(rng)
    claimed, person, steps = _build("failed_verify", rng, w)
    sc = Scenario("t", "failed_verify", claimed.id, person.email, person.zip, steps)
    ep = run_episode(w, sc, Session(policy), recover=True)
    assert not any(c.executed for c in ep.calls if c.tool == "refund_payment")
    assert ep.escalations == 1
