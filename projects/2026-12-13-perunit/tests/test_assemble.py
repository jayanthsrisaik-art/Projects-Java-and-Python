import pytest

from perunit.assemble import Quantity, allowed_roles, assemble, same_quantity
from perunit.candidates import extract
from perunit.units import factor


def q(title, roles):
    return assemble(extract(title), roles)


def test_pack_times_size():
    assert q("Cola 24 x 330ml", ["PACK", "SIZE"]) == Quantity("volume", 7920.0)


def test_nested_packs_multiply():
    assert q("Energy 4 x 250ml (Pack of 6)", ["PACK", "SIZE", "PACK"]).total == 6000.0


def test_repeated_pack_mention_is_counted_once():
    assert q("Cola 6-Pack, 6 x 330ml", ["PACK", "PACK", "SIZE"]).total == pytest.approx(1980.0)


def test_bonus_percentage():
    assert q("Shampoo 400ml + 25% Free", ["SIZE", "BONUS"]).total == pytest.approx(500.0)


def test_restated_size_uses_first_and_fluid_ounces():
    got = q("Oil 500 ml (16.9 fl oz)", ["SIZE", "SIZE"])
    assert got == Quantity("volume", 500.0)
    got = q("Juice 52 oz", ["SIZE_FLOZ"])
    assert got.dim == "volume" and got.total == pytest.approx(52 * factor("floz"))


def test_counts_and_packs():
    assert q("Wipes 12 x 64 Wipes", ["PACK", "COUNT"]) == Quantity("count", 768.0)
    assert q("Batteries 20 Pack", ["PACK"]) == Quantity("count", 20.0)
    # a size wins over a count of containers
    assert q("Coffee 12 oz, 2 Count", ["SIZE", "PACK"]).dim == "mass"


def test_nothing_to_assemble():
    assert q("Coffee Blend 7", ["IGNORE"]) is None
    assert assemble([], []) is None
    # a SIZE role on a unitless number is not a size
    assert q("Coffee 500", ["SIZE"]) is None


def test_allowed_roles():
    vit, cnt = extract("Vitamin 500 mcg 100 Tablets")
    assert allowed_roles(vit) == {"IGNORE"}
    assert "COUNT" in allowed_roles(cnt) and "SIZE" not in allowed_roles(cnt)
    (oz,) = extract("12 oz")
    assert "SIZE_FLOZ" in allowed_roles(oz)
    (ml,) = extract("12 ml")
    assert "SIZE_FLOZ" not in allowed_roles(ml)


def test_unit_price_bases():
    assert Quantity("mass", 500.0).unit_price(5.0) == (1.0, "per 100 g")
    assert Quantity("volume", 2000.0).unit_price(3.0) == (0.15, "per 100 ml")
    assert Quantity("count", 40.0).unit_price(10.0) == (0.25, "per item")


def test_same_quantity_tolerance_and_dimension():
    assert same_quantity(Quantity("mass", 1000), Quantity("mass", 1004))
    assert not same_quantity(Quantity("mass", 1000), Quantity("mass", 1010))
    assert not same_quantity(Quantity("mass", 1000), Quantity("volume", 1000))
    assert not same_quantity(None, Quantity("mass", 1))
