import json

import pytest

from streamshape import IncompleteJSON, IncrementalParser, JSONSyntaxError, Listener, parse


class Recorder(Listener):
    def __init__(self):
        self.events = []

    def on_start(self, path, kind, offset):
        self.events.append(("start", path, kind, offset))

    def on_key(self, path, key, offset):
        self.events.append(("key", path, key, offset))

    def on_string_delta(self, path, ch, offset):
        self.events.append(("str", path, ch, offset))

    def on_value(self, path, kind, value, offset):
        self.events.append(("value", path, kind, json.dumps(value), offset))


def strict_nodup_loads(text):
    def pairs(kv):
        if len({k for k, _ in kv}) < len(kv):
            raise ValueError("duplicate key")
        return dict(kv)

    def const(name):
        raise ValueError(name)

    return json.loads(text, object_pairs_hook=pairs, parse_constant=const)


DOC = '{"a": [1, -2.5e3, true, null, "x\\"y\\u00e9\\ud83d\\ude00"], "b": {"c": {}}, "d": []}'


def events_for(chunks):
    r = Recorder()
    p = IncrementalParser([r])
    for c in chunks:
        p.feed(c)
    p.finish()
    return r.events


def test_parses_like_json_loads():
    assert parse(DOC) == json.loads(DOC)


@pytest.mark.parametrize("size", [1, 2, 3, 7, 1000])
def test_events_do_not_depend_on_chunking(size):
    chunks = [DOC[i:i + size] for i in range(0, len(DOC), size)]
    assert events_for(chunks) == events_for([DOC])


def test_surrogate_pair_split_across_chunks_is_one_char():
    p = IncrementalParser()
    for c in ['"\\ud8', "3d\\u", "de00", '"']:
        p.feed(c)
    assert p.finish() == "\U0001F600"


def test_lone_surrogate_kept_like_json():
    s = '"\\ud83d\\n"'
    assert parse(s) == json.loads(s)


def test_feed_bytes_handles_split_utf8():
    data = '{"k": "é😀"}'.encode()
    p = IncrementalParser()
    for i in range(len(data)):
        p.feed_bytes(data[i:i + 1])
    assert p.finish() == {"k": "é😀"}


@pytest.mark.parametrize("bad,offset", [
    ("```json", 0), ("{'a': 1}", 1), ('{"a": tru e}', 9), ('{"a": 01}', 7), ('{"a": 1,}', 8),
    ("[1,]", 3), ('{"a" 1}', 5), ('"a\x01"', 2), ('"\\x"', 2), ("NaN", 0), ("-Infinity", 1),
    ('{"a": 1} x', 9), ('{"a": 1, "a": 2}', 11), ("1.e5", 2),
])
def test_syntax_error_offset(bad, offset):
    p = IncrementalParser()
    with pytest.raises(JSONSyntaxError) as e:
        p.feed(bad)
        p.finish()
    assert e.value.offset == offset
    with pytest.raises(ValueError):
        strict_nodup_loads(bad)  # the reference agrees it is not acceptable


def test_duplicate_keys_can_be_allowed():
    p = IncrementalParser(reject_duplicate_keys=False)
    p.feed('{"a": 1, "a": 2}')
    assert p.finish() == {"a": 2}


@pytest.mark.parametrize("text", ["", "   ", '{"a": 1', '"abc', "12", "[1, 2", "tr"])
def test_incomplete_documents(text):
    p = IncrementalParser()
    p.feed(text)
    if text == "12":
        assert p.finish() == 12  # a top-level number ends at end of stream
        return
    with pytest.raises(IncompleteJSON):
        p.finish()


def test_snapshot_never_contains_a_number_that_may_grow():
    p = IncrementalParser()
    p.feed('{"total": 12')
    assert p.snapshot() == {}
    p.feed("50, ")
    assert p.snapshot() == {"total": 1250}


def test_snapshot_partial_strings_only_on_request():
    p = IncrementalParser()
    p.feed('{"s": "hel')
    assert p.snapshot() == {}
    assert p.snapshot(partial_strings=True) == {"s": "hel"}
    p.feed('lo", "l": [1, "x')
    assert p.snapshot(partial_strings=True) == {"s": "hello", "l": [1, "x"]}


def test_repair_reports_incomplete_paths():
    p = IncrementalParser()
    p.feed('{"a": {"b": [1, 2], "c": 3')
    r = p.repair()
    assert r.value == {"a": {"b": [1, 2]}}
    assert r.incomplete == [(), ("a",), ("a", "c")]
    assert r.partial_scalar == (("a", "c"), "number", "3")


def test_error_is_sticky():
    p = IncrementalParser()
    with pytest.raises(JSONSyntaxError):
        p.feed("{]")
    with pytest.raises(JSONSyntaxError):
        p.feed("}")
