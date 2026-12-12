import json

import pytest

from streamshape import UnsupportedSchema, check_text

TICKET = json.load(open(__file__.replace("tests/test_schema.py", "samples/schemas/create_ticket.json")))


def first(schema, text):
    r = check_text(schema, text)
    return r.status, r.chars_to_detection, [v.rule for v in r.violations][:1]  # the first one


def pos(text, needle, extra=0):
    """chars read when the character at text.index(needle)+extra arrives"""
    return text.index(needle) + extra + 1


def test_enum_fails_on_first_impossible_character():
    t = '{"priority": "urgent"}'
    assert first(TICKET, t) == ("invalid", pos(t, '"urgent', 1), ["enum"])


def test_enum_prefix_of_valid_value_waits_for_the_end():
    t = '{"priority": "hig"}'
    assert first(TICKET, t)[:2] == ("invalid", pos(t, '"}'))


def test_unknown_key_fails_on_first_impossible_character():
    t = '{"reasoning": "because"}'
    status, at, rules = first(TICKET, t)
    assert status == "invalid" and rules == ["additionalProperties"]
    assert at == pos(t, "rea", 2)  # 'r' and 're' could still be refund_amount


def test_type_fails_on_opening_character():
    t = '{"refund_amount": "12.00"}'
    assert first(TICKET, t) == ("invalid", pos(t, '"12'), ["type"])


def test_max_length_fails_on_first_extra_character():
    s = {"type": "string", "maxLength": 3}
    assert first(s, '"abcdef"') == ("invalid", 5, ["maxLength"])


def test_max_items_fails_when_the_extra_item_starts():
    s = {"type": "array", "maxItems": 2}
    t = '[1, 2, {"big": "object"}]'
    assert first(s, t) == ("invalid", pos(t, "{"), ["maxItems"])


def test_required_only_at_close():
    t = '{"title": "Hello there"}'
    status, at, rules = first(TICKET, t)
    assert status == "invalid" and at == len(t) and rules == ["required"]


def test_pattern_and_minimum_at_completion():
    t = '{"customer_id": "c-1", "refund_amount": -1}'
    r = check_text(TICKET, t, stop_on_violation=False)
    got = {v.rule: v.offset for v in r.violations}
    assert got["pattern"] == t.index('",')
    assert got["minimum"] == t.index("}")  # a number ends at its delimiter


def test_integer_accepts_whole_floats_like_jsonschema():
    s = {"type": "integer"}
    assert check_text(s, "3.0").ok
    assert check_text(s, "1e2").ok
    assert not check_text(s, "2.5").ok


def test_enum_distinguishes_bool_from_int_but_not_int_from_float():
    s = {"enum": [1, None]}
    assert check_text(s, "1.0").ok
    assert not check_text(s, "true").ok
    assert first(s, '"1"')[1] == 1  # no string in the enum: fails at the quote


def test_nullable_type_list():
    s = {"type": ["number", "null"]}
    assert check_text(s, "null").ok and check_text(s, "4").ok
    assert first(s, '"x"')[1] == 1


def test_additional_properties_schema_and_false_schema():
    s = {"type": "object", "properties": {"a": False}, "additionalProperties": {"type": "integer"}}
    assert check_text(s, '{"b": 1}').ok
    assert not check_text(s, '{"b": "x"}').ok
    assert [v.rule for v in check_text(s, '{"a": 1}').violations] == ["false"]


def test_recursive_ref():
    s = {"$defs": {"node": {"type": "object", "additionalProperties": False,
                            "properties": {"v": {"type": "integer"},
                                           "kids": {"type": "array", "items": {"$ref": "#/$defs/node"}}}}},
         "$ref": "#/$defs/node"}
    assert check_text(s, '{"v": 1, "kids": [{"v": 2, "kids": [{"v": 3}]}]}').ok
    r = check_text(s, '{"v": 1, "kids": [{"v": 2, "kids": [{"w": 3}]}]}')
    assert r.violations[0].path == ("kids", 0, "kids", 0, "w")


@pytest.mark.parametrize("schema", [
    {"type": "object", "anyOf": [{}]},
    {"oneOf": []},
    {"type": "string", "contentEncoding": "base64"},
    {"properties": {"a": {"patternProperties": {}}}},
    {"$ref": "https://example.com/schema.json"},
    {"type": "decimal"},
])
def test_unsupported_keywords_fail_closed(schema):
    with pytest.raises(UnsupportedSchema):
        check_text(schema, "{}")


def test_violation_path_for_aborted_key_is_updated_when_key_completes():
    r = check_text(TICKET, '{"notes": 1}', stop_on_violation=False)
    v = [v for v in r.violations if v.rule == "additionalProperties"][0]
    assert v.path == ("notes",) and v.offset == 2
