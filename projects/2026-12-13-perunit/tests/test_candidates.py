from perunit.candidates import extract, parse_number, tokens


def vu(title):
    return [(c.value, c.unit, c.dim) for c in extract(title)]


def test_size_with_and_without_space():
    assert vu("Cola 330ml") == [(330.0, "ml", "volume")]
    assert vu("Cola 330 ml") == [(330.0, "ml", "volume")]
    assert vu("Water 1.5L") == [(1.5, "l", "volume")]


def test_multiplication_forms():
    assert vu("Cola 24 x 330ml") == [(24.0, "x", "mult"), (330.0, "ml", "volume")]
    assert vu("Yogurt 4x125g") == [(4.0, "x", "mult"), (125.0, "g", "mass")]
    # unit directly followed by "x<digit>" is still a unit
    assert vu("Pasta 500gx4") == [(500.0, "g", "mass"), (4.0, "", "none")]


def test_fluid_ounce_vs_ounce():
    assert vu("Juice 52 fl oz")[0][1] == "floz"
    assert vu("Juice 52 fl. oz.")[0][1] == "floz"
    assert vu("Juice 52 oz")[0][1] == "oz"


def test_numbers_locale():
    assert parse_number("1,5") == 1.5
    assert parse_number("1,000") == 1000.0
    assert vu("Tissue 1,000 sheets") == [(1000.0, "sheet", "count")]
    assert vu("Coffee 1,5 kg") == [(1.5, "kg", "mass")]


def test_strength_and_percent_and_unknown_units():
    assert vu("Vitamin D 2000 IU") == [(2000.0, "iu", "strength")]
    assert vu("Chocolate 70% Cocoa") == [(70.0, "%", "pct")]
    assert vu("Plates 9 inch") == [(9.0, "", "none")]


def test_letters_after_unit_block_the_unit():
    # "l" in "large", "g" in "grain", "x" in "xl" are not units
    assert vu("12 large")[0][1] == ""
    assert vu("6 grain bread")[0][1] == ""
    assert vu("2xl shirt")[0][1] == ""


def test_modifier_between_count_and_unit():
    assert vu("Toilet Paper 12 Mega Rolls") == [(12.0, "roll", "count")]
    assert vu("18 Large Eggs") == [(18.0, "egg", "count")]
    # a modifier does not link a number to a size unit
    assert vu("Coffee 2 Large 500g") == [(2.0, "", "none"), (500.0, "g", "mass")]


def test_hyphen_between_numbers_is_not_a_link():
    assert vu("Soda 12-12 oz cans") == [(12.0, "", "none"), (12.0, "oz", "mass")]


def test_spans_and_tokens():
    t = "Cola 24 x 330ml Cans"
    c = extract(t)
    assert [t[x.start:x.end] for x in c] == ["24 x", "330ml"]
    assert c[1].num_start == t.index("330")
    assert tokens("Pack of 6, 330ml") == ["pack", "of", "<n>", ",", "<n>", "ml"]
