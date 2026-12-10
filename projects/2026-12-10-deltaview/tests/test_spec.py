import copy

import pytest

from deltaview.spec import SpecError, parse_spec
from deltaview.synth import SPEC


def mutate(fn):
    s = copy.deepcopy(SPEC)
    fn(s)
    return s


def test_sample_spec_parses():
    spec = parse_spec(SPEC)
    v = spec.view("revenue_by_region")
    assert v.join.kind == "left"
    assert [g.name for g in v.group_by] == ["region", "status"]
    # one argument column shared by five aggregates
    assert [str(a) for a in v.args] == ["orders.amount_cents", "orders.sku"]


@pytest.mark.parametrize(
    "fn, msg",
    [
        (lambda s: s["views"][0]["join"].update(on={"customer_id": "region"}), "primary key"),
        (lambda s: s["views"][0]["group_by"].append("orders.nope"), "unknown column"),
        (lambda s: s["views"][1]["group_by"].append("customers.region"), "does not read"),
        (lambda s: s["views"][0]["aggregates"].update(x=["sum", "orders.sku"]), "TEXT"),
        (lambda s: s["views"][0]["aggregates"].update(region=["count", "*"]), "duplicate output"),
        (lambda s: s["views"][0]["aggregates"].update(x=["median", "orders.amount_cents"]), "unknown aggregate"),
        (lambda s: s["views"][0]["aggregates"].update(x=["sum", "*"]), "only count"),
        (lambda s: s["views"][0]["where"].append(["orders.status", "like", "x%"]), "unsupported operator"),
        (lambda s: s["views"][0]["where"].append(["orders.status", "=", None]), "is_null"),
        (lambda s: s["views"][0]["where"].append(["orders.status", "in", []]), "non-empty list"),
        (lambda s: s["views"][0].update(name="_hidden"), "reserved"),
        (lambda s: s["views"][0].update(name="orders"), "unique"),
        (lambda s: s["views"].append(copy.deepcopy(s["views"][1])), "unique"),
        (lambda s: s["tables"]["orders"].update(key=["nope"]), "key column"),
        (lambda s: s["tables"]["orders"]["columns"].update(x="BLOB"), "type must be"),
        (lambda s: s["views"][0]["join"].update(type="full"), "inner' or 'left"),
        (lambda s: s["views"][0]["join"].update(table="orders"), "self-joins"),
    ],
)
def test_invalid_specs_are_rejected(fn, msg):
    with pytest.raises(SpecError, match=msg):
        parse_spec(mutate(fn))


def test_group_alias_resolves_name_clash():
    def fn(s):
        s["views"][0]["group_by"] = ["customers.region", {"col": "orders.status", "as": "order_status"}]
    v = parse_spec(mutate(fn)).view("revenue_by_region")
    assert [g.name for g in v.group_by] == ["region", "order_status"]
