from perunit.assemble import Quantity, allowed_roles, same_quantity
from perunit.baseline import baseline_parse
from perunit.evaluate import split_families
from perunit.model import RoleModel, size_conflict
from perunit.candidates import extract
from perunit.evaluate import train
from perunit.synth import generate


def test_model_beats_baseline_on_unseen_products():
    data = generate(3000, seed=21)
    tr, _, te = split_families(data, seed=21)
    m = train([x for x in data if x.family in tr])
    test = [x for x in data if x.family in te]
    acc_m = sum(same_quantity(m.parse(x.title).quantity, Quantity(x.dim, x.total)) for x in test) / len(test)
    acc_b = sum(same_quantity(baseline_parse(x.title), Quantity(x.dim, x.total)) for x in test) / len(test)
    assert acc_m > 0.95
    assert acc_m > acc_b + 0.1


def test_decoding_only_uses_allowed_roles(small_model):
    for x in generate(300, seed=77):
        p = small_model.parse(x.title)
        for c, r in zip(p.candidates, p.roles):
            assert r in allowed_roles(c), (x.title, c, r)


def test_known_hard_cases(small_model):
    p = small_model.parse("Trash Bags 13 Gallon, 80 Count")
    assert p.quantity == Quantity("count", 80.0)
    p = small_model.parse("Vitamin C 1000mg, 100 Tablets")
    assert p.quantity == Quantity("count", 100.0)


def test_empty_and_numberless_titles(small_model):
    p = small_model.parse("Organic Bananas")
    assert p.quantity is None and p.confidence == 0.0
    assert small_model.parse("").quantity is None


def test_conflicting_sizes_lower_confidence():
    cands = extract("Coffee 250g (1 kg)")
    assert size_conflict(cands, ["SIZE", "SIZE"])
    cands = extract("Oil 500 ml (16.9 fl oz)")
    assert not size_conflict(cands, ["SIZE", "SIZE"])


def test_save_load_roundtrip(small_model, tmp_path):
    path = tmp_path / "m.pkl"
    small_model.save(path)
    loaded = RoleModel.load(path)
    assert loaded.fingerprint() == small_model.fingerprint()
    t = "Cola 24 x 330ml"
    assert loaded.parse(t).quantity == small_model.parse(t).quantity


def test_as_dict_includes_unit_price(small_model):
    d = small_model.parse("Cola 24 x 330ml").as_dict(price=7.92)
    assert d["dimension"] == "volume" and d["total"] == 7920.0
    assert d["unit_price"] == 0.1 and d["unit_price_basis"] == "per 100 ml"
