"""Split-free classic Bloom filter with double hashing over BLAKE2b."""

from __future__ import annotations

import hashlib
import math
import struct


def canonical(ctype: str, value) -> bytes | None:
    """Byte key used for hashing. Returns None if the value can never equal a stored value."""
    if ctype in ("int", "date"):
        if isinstance(value, float):
            if not value.is_integer():
                return None
            value = int(value)
        return b"i" + str(int(value)).encode()
    if ctype == "float":
        v = float(value)
        if v == 0.0:
            v = 0.0  # -0.0 == 0.0
        return b"f" + struct.pack("<d", v)
    return b"s" + str(value).encode("utf-8")


def _hashes(key: bytes) -> tuple[int, int]:
    d = hashlib.blake2b(key, digest_size=16).digest()
    return int.from_bytes(d[:8], "little"), int.from_bytes(d[8:], "little") | 1


class Bloom:
    def __init__(self, nbits: int, k: int, bits: bytearray | None = None):
        if nbits <= 0 or k <= 0:
            raise ValueError("bloom needs nbits > 0 and k > 0")
        self.nbits = nbits
        self.k = k
        self.bits = bits if bits is not None else bytearray((nbits + 7) // 8)

    @classmethod
    def for_capacity(cls, n: int, fpp: float = 0.01) -> "Bloom":
        n = max(n, 1)
        nbits = max(64, math.ceil(-n * math.log(fpp) / (math.log(2) ** 2)))
        k = max(1, round(nbits / n * math.log(2)))
        return cls(nbits, k)

    def add(self, key: bytes) -> None:
        h1, h2 = _hashes(key)
        for i in range(self.k):
            b = (h1 + i * h2) % self.nbits
            self.bits[b >> 3] |= 1 << (b & 7)

    def might_contain(self, key: bytes) -> bool:
        h1, h2 = _hashes(key)
        for i in range(self.k):
            b = (h1 + i * h2) % self.nbits
            if not self.bits[b >> 3] & (1 << (b & 7)):
                return False
        return True

    def to_bytes(self) -> bytes:
        return struct.pack("<IB", self.nbits, self.k) + bytes(self.bits)

    @classmethod
    def from_bytes(cls, data: bytes) -> "Bloom":
        if len(data) < 5:
            raise ValueError("truncated bloom filter")
        nbits, k = struct.unpack_from("<IB", data, 0)
        bits = bytearray(data[5:])
        if len(bits) != (nbits + 7) // 8:
            raise ValueError("bloom filter size mismatch")
        return cls(nbits, k, bits)
