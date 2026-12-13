from perunit.assemble import Quantity, assemble, same_quantity
from perunit.baseline import baseline_parse
from perunit.candidates import extract
from perunit.evaluate import split_families
from perunit.synth import generate


def test_labels_align_and_reproduce_the_true_quantity():
    for x in generate(3000, seed=5):
        cands = extract(x.title)
        assert set(x.labels) <= {c.num_start for c in cands}, x.title
        assert same_quantity(assemble(cands, x.candidate_roles()), Quantity(x.dim, x.total)), x.title


def test_generation_is_deterministic():
    a = [(x.title, x.price) for x in generate(200, seed=9)]
    b = [(x.title, x.price) for x in generate(200, seed=9)]
    assert a == b
    assert a != [(x.title, x.price) for x in generate(200, seed=10)]


def test_family_split_is_disjoint_and_complete():
    data = generate(2000, seed=1)
    tr, va, te = split_families(data, seed=1)
    assert not (tr & va) and not (tr & te) and not (va & te)
    assert tr | va | te == {x.family for x in data}


def test_baseline_behaviour():
    assert baseline_parse("Cola 24 x 330ml") == Quantity("volume", 7920.0)
    assert baseline_parse("Cola 330ml x 24") == Quantity("volume", 7920.0)
    assert baseline_parse("Tea Bags 80 ct, Pack of 6") == Quantity("count", 480.0)
    # the traps the model is meant to avoid
    assert baseline_parse("Orange Juice 52 oz").dim == "mass"
    assert baseline_parse("Vitamin C 500mg 100 Tablets").dim == "mass"
    assert baseline_parse("Trash Bags 13 Gallon 80 Count").dim == "volume"
    assert baseline_parse("no numbers here") is None
