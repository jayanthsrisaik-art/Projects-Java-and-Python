import random

import pytest

from colzone.bits import get_svarint, get_uvarint, pack_bits, put_svarint, put_uvarint, unpack_bits, unzigzag, zigzag
from colzone.encodings import CorruptChunk, applicable, decode_chunk, decode_values, encode_chunk, encode_values


def test_varints_roundtrip():
    rng = random.Random(1)
    vals = [0, 1, -1, 127, 128, -(1 << 63), (1 << 63) - 1] + [rng.randint(-10**12, 10**12) for _ in range(200)]
    buf = bytearray()
    for v in vals:
        put_svarint(buf, v)
    pos = 0
    for v in vals:
        got, pos = get_svarint(bytes(buf), pos)
        assert got == v
    assert pos == len(buf)
    assert all(unzigzag(zigzag(v)) == v for v in vals)


def test_uvarint_rejects_negative_and_truncation():
    with pytest.raises(ValueError):
        put_uvarint(bytearray(), -1)
    with pytest.raises(ValueError):
        get_uvarint(b"\x80\x80", 0)


@pytest.mark.parametrize("width", [0, 1, 3, 7, 8, 13, 31, 64])
def test_bitpack_roundtrip(width):
    rng = random.Random(width)
    vals = [rng.randrange(1 << width) if width else 0 for _ in range(1001)]
    data = pack_bits(vals, width)
    assert len(data) == (1001 * width + 7) // 8
    got, end = unpack_bits(data, 0, len(vals), width)
    assert got == vals and end == len(data)


def test_bitpack_overflow_rejected():
    with pytest.raises(ValueError):
        pack_bits([8], 3)


VALUES = {
    "int": [5, 5, 5, -3, 10**15, 0, 7, 7],
    "date": [20000, 20000, 20001, 20003, 20003],
    "float": [1.5, -0.0, 2.25, 1.5, 1e300],
    "string": ["a", "", "héllo", "a", "a", "z" * 300],
}


@pytest.mark.parametrize("ctype", list(VALUES))
def test_every_encoding_roundtrips(ctype):
    vals = VALUES[ctype]
    for enc in applicable(ctype):
        body = encode_values(ctype, enc, vals)
        assert body is not None, enc
        got, end = decode_values(ctype, enc, body, 0, len(vals))
        assert got == vals, enc
        assert end == len(body)


def test_chooser_picks_smallest_and_handles_nulls():
    sorted_ints = list(range(1_000_000, 1_010_000))
    payload, enc, codec, raw = encode_chunk("int", sorted_ints, compress=False)
    assert enc == "DELTA"  # constant delta -> width 0
    assert raw < 20
    low_card = ["US", "DE", "IN"] * 3000
    _, enc, _, _ = encode_chunk("string", low_card, compress=False)
    assert enc == "DICT"
    runs = ["a"] * 5000 + ["b"] * 5000
    _, enc, _, _ = encode_chunk("string", runs, compress=False)
    assert enc == "RLE"
    with_nulls = [None, 1.5, None, None, 2.5]
    payload, enc, codec, _ = encode_chunk("float", with_nulls)
    assert decode_chunk("float", payload, enc, codec, 5) == with_nulls
    all_null = [None] * 10
    payload, enc, codec, _ = encode_chunk("string", all_null)
    assert decode_chunk("string", payload, enc, codec, 10) == all_null


def test_encoding_restriction_is_honoured():
    _, enc, _, _ = encode_chunk("int", list(range(100)), allowed=("PLAIN",))
    assert enc == "PLAIN"


def test_out_of_range_int_rejected():
    with pytest.raises(ValueError):
        encode_values("int", "PLAIN", [1 << 63])


def test_corrupt_payload_detected():
    payload, enc, codec, _ = encode_chunk("string", ["x", "y"] * 10, compress=False)
    with pytest.raises(CorruptChunk):
        decode_chunk("string", payload[:-1], enc, codec, 20)
    with pytest.raises(CorruptChunk):
        decode_chunk("string", payload + b"\x00", enc, codec, 20)
