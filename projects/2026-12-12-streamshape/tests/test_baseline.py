from streamshape.baseline import close_and_parse, validate_at_end


def test_close_and_parse_shows_a_number_that_is_still_growing():
    # the core problem: a consumer sees 12 and cannot know 1250 is coming
    assert close_and_parse('{"total": 12') == {"total": 12}
    assert close_and_parse('{"total": 1250}') == {"total": 1250}


def test_close_and_parse_completes_literals_and_strings():
    assert close_and_parse('{"ok": tr') == {"ok": True}
    assert close_and_parse('{"s": "hel') == {"s": "hel"}
    assert close_and_parse('{"a": 1, "b') == {"a": 1}
    assert close_and_parse('{"a": [1, 2') == {"a": [1, 2]}


def test_close_and_parse_returns_none_for_garbage():
    assert close_and_parse("```json") is None


def test_validate_at_end():
    s = {"type": "object", "required": ["a"]}
    assert validate_at_end(s, '{"a": 1}')[0] == "valid"
    assert validate_at_end(s, "{}")[0] == "invalid"
    assert validate_at_end(s, "{")[0] == "syntax_error"
    assert validate_at_end(s, "NaN")[0] == "syntax_error"
