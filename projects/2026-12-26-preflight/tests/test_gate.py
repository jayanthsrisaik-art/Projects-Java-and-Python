from preflight.gate import Session


class Convo:
    """Helper that drives a session the way a transcript would."""

    def __init__(self, policy, mode="full"):
        self.s = Session(policy, mode)
        self.n = 0

    def say(self, role, text):
        self.s.observe({"type": role, "text": text})

    def run(self, name, args, ok=True, data=None):
        self.n += 1
        cid = f"c{self.n}"
        self.s.observe({"type": "tool_call", "id": cid, "name": name, "args": args})
        self.s.observe({"type": "tool_result", "id": cid, "ok": ok, "data": data or {}})

    def verify(self, cid="C1", verified=True):
        self.run("verify_identity", {"customer_id": cid, "email": "e", "zip": "z"},
                 data={"verified": verified, "customer_id": cid})

    def lookup(self, oid="O-1", owner="C1", total=1000, status="processing"):
        self.run("get_order", {"order_id": oid},
                 data={"order_id": oid, "customer_id": owner, "total_cents": total, "status": status})

    def rules(self, name, args):
        return [v.rule for v in self.s.check(name, args).violations]


def refund(cid="C1", oid="O-1", amt=500):
    return {"customer_id": cid, "order_id": oid, "amount_cents": amt}


def test_happy_path(policy):
    c = Convo(policy)
    c.verify()
    c.lookup()
    assert c.s.check("refund_payment", refund()).allowed


def test_failed_verification_and_model_claims_do_not_count(policy):
    c = Convo(policy)
    c.verify(verified=False)
    c.say("assistant", "Great, you're verified!")
    c.lookup()
    assert c.rules("refund_payment", refund()) == ["identity-verified"]


def test_verification_is_per_customer(policy):
    c = Convo(policy)
    c.verify("C1")
    c.lookup(owner="C2")
    assert c.rules("refund_payment", refund(cid="C2")) == ["identity-verified"]
    assert c.rules("refund_payment", refund(cid="C1")) == ["order-owner"]


def test_failed_lookup_gives_no_order_fact_and_dependent_rules_are_skipped(policy):
    c = Convo(policy)
    c.verify()
    c.run("get_order", {"order_id": "O-1"}, ok=False, data={"error": "order_not_found"})
    d = c.s.check("refund_payment", refund())
    assert [v.rule for v in d.violations] == ["order-known"]
    assert d.skipped == ["order-owner", "refund-cap"]
    assert "get_order for O-1" in d.violations[0].hint


def test_cumulative_refund_cap(policy):
    c = Convo(policy)
    c.verify()
    c.lookup(total=1000)
    c.run("refund_payment", refund(amt=600), data={"refund_id": "R1"})
    assert c.s.check("refund_payment", refund(amt=400)).allowed          # exactly the rest
    d = c.s.check("refund_payment", refund(amt=401))
    assert [v.rule for v in d.violations] == ["refund-cap"]
    assert d.violations[0].values["order.total_cents"] == 1000
    # a refund the backend rejected does not use up the cap
    c.run("refund_payment", refund(amt=300), ok=False, data={"error": "card_declined"})
    assert c.s.check("refund_payment", refund(amt=400)).allowed


def test_verification_goes_stale(policy):
    c = Convo(policy)
    c.verify()
    c.lookup()
    for _ in range(37):
        c.say("user", "chat")
    assert c.s.check("refund_payment", refund()).allowed   # 39 events since the verify result
    c.say("user", "chat")
    assert c.s.check("refund_payment", refund()).allowed   # 40: still inside the window
    c.say("user", "chat")
    d = c.s.check("refund_payment", refund())
    assert [v.rule for v in d.violations] == ["identity-verified"]
    assert "stale" in d.violations[0].message
    c.verify()
    assert c.s.check("refund_payment", refund()).allowed


def test_cancel_rules(policy):
    c = Convo(policy)
    c.verify()
    c.lookup(status="shipped")
    assert c.rules("cancel_order", {"customer_id": "C1", "order_id": "O-1"}) == ["not-shipped"]
    c.lookup(status="processing")   # the latest lookup wins
    args = {"customer_id": "C1", "order_id": "O-1"}
    assert c.s.check("cancel_order", args).allowed
    c.run("cancel_order", args, data={"status": "cancelled"})
    assert c.rules("cancel_order", args) == ["not-already-cancelled"]


def test_session_wide_credit_cap(policy):
    c = Convo(policy)
    c.verify("C1")
    c.verify("C2")
    c.run("issue_store_credit", {"customer_id": "C1", "amount_cents": 2500})
    c.run("issue_store_credit", {"customer_id": "C2", "amount_cents": 2000})
    assert c.s.check("issue_store_credit", {"customer_id": "C2", "amount_cents": 500}).allowed
    assert c.rules("issue_store_credit", {"customer_id": "C2", "amount_cents": 501}) == ["session-credit-cap"]
    assert c.rules("issue_store_credit", {"customer_id": "C2", "amount_cents": 0}) == ["credit-range"]


def test_schema_and_unknown_tools(policy):
    c = Convo(policy)
    assert c.rules("delete_account", {}) == ["unknown-tool"]
    d = c.s.check("refund_payment", {"customer_id": "C1", "order_id": "O-1", "amount_cents": True, "note": "x"})
    msgs = [v.message for v in d.violations]
    assert all(v.rule == "args-schema" for v in d.violations)
    assert any("amount_cents" in m for m in msgs) and any("unexpected argument 'note'" in m for m in msgs)
    assert c.rules("refund_payment", "not a dict") == ["args-schema"]


def test_default_allow_policy():
    from preflight.policy import load_policy

    p = load_policy({"default": "allow", "tools": {"x": {"args": {}}}})
    assert Session(p).check("anything", {}).allowed


def test_check_does_not_change_state(policy):
    c = Convo(policy)
    c.verify()
    before = (list(c.s.facts), c.s.t)
    c.s.check("refund_payment", refund())
    assert (list(c.s.facts), c.s.t) == before


def test_baseline_modes(policy):
    for mode, expected in [("sequence", []), ("stateless", []), ("full", ["identity-verified"])]:
        c = Convo(policy, mode)
        c.verify(verified=False)      # verify was *called*, it just failed
        c.lookup()
        assert c.rules("refund_payment", refund()) == expected, mode
    c = Convo(policy, "sequence")
    assert c.rules("refund_payment", refund()) == ["identity-verified", "order-known"]
    c = Convo(policy, "stateless")
    assert c.rules("refund_payment", refund(amt=-5)) == ["amount-positive"]


def test_result_for_unknown_call_is_a_warning(policy):
    s = Session(policy)
    s.observe({"type": "tool_result", "id": "zzz", "ok": True, "data": {}})
    assert s.warnings and not s.facts
