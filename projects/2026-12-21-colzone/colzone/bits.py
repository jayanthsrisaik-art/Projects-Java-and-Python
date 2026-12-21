"""Low-level byte helpers: unsigned/zigzag varints and fixed-width bit packing."""

from __future__ import annotations


def zigzag(n: int) -> int:
    return (n << 1) if n >= 0 else ((-n) << 1) - 1


def unzigzag(z: int) -> int:
    return (z >> 1) if not (z & 1) else -((z + 1) >> 1)


def put_uvarint(out: bytearray, n: int) -> None:
    if n < 0:
        raise ValueError("uvarint must be non-negative")
    while n >= 0x80:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)


def get_uvarint(buf: bytes, pos: int) -> tuple[int, int]:
    shift = 0
    result = 0
    while True:
        if pos >= len(buf):
            raise ValueError("truncated varint")
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            return result, pos
        shift += 7


def put_svarint(out: bytearray, n: int) -> None:
    put_uvarint(out, zigzag(n))


def get_svarint(buf: bytes, pos: int) -> tuple[int, int]:
    z, pos = get_uvarint(buf, pos)
    return unzigzag(z), pos


def bit_width(max_value: int) -> int:
    return max_value.bit_length()


def pack_bits(values: list[int], width: int) -> bytes:
    """Little-endian bit packing of non-negative ints that fit in `width` bits."""
    if width == 0:
        return b""
    out = bytearray()
    acc = 0
    nbits = 0
    limit = 1 << width
    for v in values:
        if v < 0 or v >= limit:
            raise ValueError(f"value {v} does not fit in {width} bits")
        acc |= v << nbits
        nbits += width
        while nbits >= 8:
            out.append(acc & 0xFF)
            acc >>= 8
            nbits -= 8
    if nbits:
        out.append(acc & 0xFF)
    return bytes(out)


def packed_size(count: int, width: int) -> int:
    return (count * width + 7) // 8


def unpack_bits(buf: bytes, pos: int, count: int, width: int) -> tuple[list[int], int]:
    if width == 0:
        return [0] * count, pos
    nbytes = packed_size(count, width)
    end = pos + nbytes
    if end > len(buf):
        raise ValueError("truncated bit-packed run")
    mask = (1 << width) - 1
    res = []
    append = res.append
    acc = 0
    nbits = 0
    i = pos
    for _ in range(count):
        while nbits < width:
            acc |= buf[i] << nbits
            i += 1
            nbits += 8
        append(acc & mask)
        acc >>= width
        nbits -= width
    return res, end
