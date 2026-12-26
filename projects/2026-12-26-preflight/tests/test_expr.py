import pytest

from preflight.expr import EvalError, Expr, PolicyError, Unbound, render


@pytest.mark.parametrize("src", [
    "__import__('os')", "args['x']", "(lambda: 1)()", "args.__class__", "open('f')",
    "sum(args.x, 'y')", "count('f', **args)", "[x for x in args]", "args.x if 1 else 2",
    "args.x / 2", "", "args.x ==",
])
def test_rejects_unsafe_or_malformed(src):
    with pytest.raises(PolicyError):
        Expr(src)


def test_attribute_arithmetic_and_comparison():
    e = Expr("args.amount + 5 <= order.total and order.status in ['processing', 'new']")
    env = {"args": {"amount": 10}, "order": {"total": 15, "status": "processing"}}
    assert e.eval(env) is True
    env["order"]["total"] = 14
    assert e.eval(env) is False
    assert e.names == {"args", "order"}


def test_chained_comparison_and_not():
    assert Expr("0 < args.x <= 3").eval({"args": {"x": 3}}) is True
    assert Expr("not args.flag").eval({"args": {"flag": False}}) is True


def test_unbound_name_and_missing_field():
    with pytest.raises(Unbound) as ei:
        Expr("order.total > 0").eval({"args": {}})
    assert ei.value.name == "order"
    with pytest.raises(EvalError):
        Expr("args.missing > 0").eval({"args": {}})


def test_type_errors_fail_loudly():
    with pytest.raises(EvalError):
        Expr("args.x + 1 > 0").eval({"args": {"x": "1"}})
    with pytest.raises(EvalError):
        Expr("args.x < 1").eval({"args": {"x": "a"}})
    with pytest.raises(EvalError):  # booleans are not numbers
        Expr("args.x + 1 > 0").eval({"args": {"x": True}})


def test_aggregates_and_trace():
    calls = []

    def agg(func, fact, field, where):
        calls.append((func, fact, field, where))
        return 7

    e = Expr("args.a + sum('refunded', 'amount', order_id=args.o) <= 10")
    trace = {}
    assert e.eval({"args": {"a": 3, "o": "O-1"}}, agg, trace) is True
    assert calls == [("sum", "refunded", "amount", {"order_id": "O-1"})]
    assert trace["sum('refunded', 'amount', order_id=args.o)"] == 7
    assert e.fact_refs == [("refunded", "amount", ["order_id"])]
    with pytest.raises(EvalError):
        e.eval({"args": {"a": 3, "o": "O-1"}})  # no aggregator available


def test_render():
    env = {"args": {"customer_id": "C1"}}
    assert render("verify {args.customer_id} ({args.nope})", env) == "verify C1 ({args.nope})"
