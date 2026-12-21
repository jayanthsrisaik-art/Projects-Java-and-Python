"""Per-column-chunk value encodings and the size-based chooser.

All encodings operate on the *non-null* values of one column chunk; nulls are
carried separately in a validity bitmap (see `encode_chunk`).

  PLAIN  int/date: 8-byte little-endian; float: 8-byte IEEE; string: varint length + UTF-8
  DICT   distinct values (PLAIN) + bit-packed indices
  RLE    run values (PLAIN) + varint run lengths
  DELTA  int/date only: first value, min delta, bit-packed (delta - min delta)
  FOR    int/date only: frame of reference - min, bit-packed (value - min)
"""

from __future__ import annotations

import struct
import zlib

from .bits import (
    bit_width,
    get_svarint,
    get_uvarint,
    pack_bits,
    put_svarint,
    put_uvarint,
    unpack_bits,
)

ENCODINGS = ("PLAIN", "DICT", "RLE", "DELTA", "FOR")
INTEGER_TYPES = ("int", "date")
MAX_DICT = 1 << 16
_I64_MIN, _I64_MAX = -(1 << 63), (1 << 63) - 1


class CorruptChunk(ValueError):
    pass


def applicable(ctype: str) -> tuple[str, ...]:
    if ctype in INTEGER_TYPES:
        return ENCODINGS
    return ("PLAIN", "DICT", "RLE")


# ---------------------------------------------------------------- PLAIN
def _plain_encode(ctype: str, values: list, out: bytearray) -> None:
    if ctype in INTEGER_TYPES:
        for v in values:
            if not _I64_MIN <= v <= _I64_MAX:
                raise ValueError(f"int {v} outside signed 64-bit range")
        out += struct.pack(f"<{len(values)}q", *values)
    elif ctype == "float":
        out += struct.pack(f"<{len(values)}d", *values)
    else:
        for s in values:
            b = s.encode("utf-8")
            put_uvarint(out, len(b))
            out += b


def _plain_decode(ctype: str, buf: bytes, pos: int, count: int) -> tuple[list, int]:
    if ctype in INTEGER_TYPES or ctype == "float":
        fmt = f"<{count}{'q' if ctype != 'float' else 'd'}"
        end = pos + 8 * count
        if end > len(buf):
            raise CorruptChunk("truncated PLAIN values")
        return list(struct.unpack_from(fmt, buf, pos)), end
    res = []
    for _ in range(count):
        n, pos = get_uvarint(buf, pos)
        if pos + n > len(buf):
            raise CorruptChunk("truncated string")
        res.append(buf[pos : pos + n].decode("utf-8"))
        pos += n
    return res, pos


# ---------------------------------------------------------------- encoders
def encode_values(ctype: str, encoding: str, values: list) -> bytes | None:
    """Encode values; returns None if the encoding is not usable for this data."""
    out = bytearray()
    if encoding == "PLAIN":
        _plain_encode(ctype, values, out)
    elif encoding == "DICT":
        index: dict = {}
        ids = []
        for v in values:
            i = index.get(v)
            if i is None:
                if len(index) >= MAX_DICT:
                    return None
                i = index[v] = len(index)
            ids.append(i)
        dictionary = list(index)
        put_uvarint(out, len(dictionary))
        _plain_encode(ctype, dictionary, out)
        w = bit_width(len(dictionary) - 1) if dictionary else 0
        out.append(w)
        out += pack_bits(ids, w)
    elif encoding == "RLE":
        run_vals: list = []
        run_lens: list[int] = []
        for v in values:
            if run_vals and run_vals[-1] == v:
                run_lens[-1] += 1
            else:
                run_vals.append(v)
                run_lens.append(1)
        put_uvarint(out, len(run_vals))
        _plain_encode(ctype, run_vals, out)
        for n in run_lens:
            put_uvarint(out, n)
    elif encoding == "DELTA":
        if ctype not in INTEGER_TYPES:
            return None
        if not values:
            return b""
        deltas = [b - a for a, b in zip(values, values[1:])]
        mn = min(deltas) if deltas else 0
        w = bit_width(max(deltas) - mn) if deltas else 0
        if w > 64:
            return None
        put_svarint(out, values[0])
        put_svarint(out, mn)
        out.append(w)
        out += pack_bits([d - mn for d in deltas], w)
    elif encoding == "FOR":
        if ctype not in INTEGER_TYPES:
            return None
        if not values:
            return b""
        mn = min(values)
        w = bit_width(max(values) - mn)
        if w > 64:
            return None
        put_svarint(out, mn)
        out.append(w)
        out += pack_bits([v - mn for v in values], w)
    else:
        raise ValueError(f"unknown encoding {encoding!r}")
    return bytes(out)


def decode_values(ctype: str, encoding: str, buf: bytes, pos: int, count: int) -> tuple[list, int]:
    try:
        if encoding == "PLAIN":
            return _plain_decode(ctype, buf, pos, count)
        if encoding == "DICT":
            n, pos = get_uvarint(buf, pos)
            dictionary, pos = _plain_decode(ctype, buf, pos, n)
            w = buf[pos]
            pos += 1
            ids, pos = unpack_bits(buf, pos, count, w)
            return [dictionary[i] for i in ids], pos
        if encoding == "RLE":
            n, pos = get_uvarint(buf, pos)
            run_vals, pos = _plain_decode(ctype, buf, pos, n)
            res: list = []
            for v in run_vals:
                k, pos = get_uvarint(buf, pos)
                res.extend([v] * k)
            if len(res) != count:
                raise CorruptChunk("RLE run lengths do not add up")
            return res, pos
        if encoding == "DELTA":
            if count == 0:
                return [], pos
            first, pos = get_svarint(buf, pos)
            mn, pos = get_svarint(buf, pos)
            w = buf[pos]
            pos += 1
            packed, pos = unpack_bits(buf, pos, count - 1, w)
            res = [first]
            cur = first
            for p in packed:
                cur += p + mn
                res.append(cur)
            return res, pos
        if encoding == "FOR":
            if count == 0:
                return [], pos
            mn, pos = get_svarint(buf, pos)
            w = buf[pos]
            pos += 1
            packed, pos = unpack_bits(buf, pos, count, w)
            return [p + mn for p in packed], pos
    except (IndexError, KeyError, struct.error, UnicodeDecodeError) as exc:
        raise CorruptChunk(f"cannot decode {encoding}: {exc}") from exc
    except ValueError as exc:
        raise CorruptChunk(str(exc)) from exc
    raise CorruptChunk(f"unknown encoding {encoding!r}")


# ---------------------------------------------------------------- chunks
def encode_chunk(
    ctype: str, column_values: list, allowed: tuple[str, ...] | None = None, compress: bool = True
) -> tuple[bytes, str, str, int]:
    """Encode one column chunk (with nulls). Returns (payload, encoding, codec, raw_size)."""
    rows = len(column_values)
    non_null = [v for v in column_values if v is not None]
    has_nulls = len(non_null) != rows
    head = bytearray([1 if has_nulls else 0])
    if has_nulls:
        head += pack_bits([0 if v is None else 1 for v in column_values], 1)
    best: tuple[int, str, bytes] | None = None
    for enc in allowed or applicable(ctype):
        if enc not in applicable(ctype):
            continue
        body = encode_values(ctype, enc, non_null)
        if body is None:
            continue
        if best is None or len(body) < best[0]:
            best = (len(body), enc, body)
    if best is None:
        raise ValueError(f"no usable encoding for {ctype} among {allowed}")
    raw = bytes(head) + best[2]
    codec = "none"
    payload = raw
    if compress and len(raw) >= 64:
        z = zlib.compress(raw, 6)
        if len(z) <= 0.9 * len(raw):
            payload, codec = z, "zlib"
    return payload, best[1], codec, len(raw)


def decode_chunk(ctype: str, payload: bytes, encoding: str, codec: str, rows: int) -> list:
    if codec == "zlib":
        try:
            raw = zlib.decompress(payload)
        except zlib.error as exc:
            raise CorruptChunk(f"zlib: {exc}") from exc
    elif codec == "none":
        raw = payload
    else:
        raise CorruptChunk(f"unknown codec {codec!r}")
    if not raw:
        raise CorruptChunk("empty chunk")
    pos = 1
    if raw[0] & 1:
        valid, pos = unpack_bits(raw, 1, rows, 1)
        nn = sum(valid)
    else:
        valid = None
        nn = rows
    values, end = decode_values(ctype, encoding, raw, pos, nn)
    if end != len(raw):
        raise CorruptChunk("trailing bytes in chunk")
    if valid is None:
        return values
    it = iter(values)
    return [next(it) if b else None for b in valid]
