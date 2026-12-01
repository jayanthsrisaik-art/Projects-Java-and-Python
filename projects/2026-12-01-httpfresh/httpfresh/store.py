"""Storage back-ends for cached responses.

A *primary key* is the normalised URL. Each primary key can hold several
*variants* (RFC 9111 §4.1 secondary keys), one per distinct combination of
the request header values named by the stored response's ``Vary``.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Protocol

from .headers import Headers, normalize_field_value


@dataclass
class StoredResponse:
    url: str
    status: int
    headers: Headers
    body: bytes
    request_time: float
    response_time: float
    # (lower-cased header name, normalised request value or None) for each
    # field named in Vary, in Vary order.
    vary_values: list[tuple[str, str | None]] = field(default_factory=list)

    @property
    def variant_key(self) -> str:
        return json.dumps(self.vary_values)

    def matches(self, request_headers: Headers) -> bool:
        return all(
            normalize_field_value(request_headers.get(name)) == value for name, value in self.vary_values
        )

    def to_json(self) -> dict:
        return {
            "url": self.url,
            "status": self.status,
            "headers": self.headers.items(),
            "body": self.body.hex(),
            "request_time": self.request_time,
            "response_time": self.response_time,
            "vary_values": self.vary_values,
        }

    @classmethod
    def from_json(cls, data: dict) -> "StoredResponse":
        return cls(
            url=data["url"],
            status=data["status"],
            headers=Headers([tuple(h) for h in data["headers"]]),
            body=bytes.fromhex(data["body"]),
            request_time=data["request_time"],
            response_time=data["response_time"],
            vary_values=[tuple(v) for v in data["vary_values"]],
        )


def vary_values_for(vary_header: str | None, request_headers: Headers) -> list[tuple[str, str | None]]:
    names: list[str] = []
    for raw in (vary_header or "").split(","):
        name = raw.strip().lower()
        if name and name not in names:
            names.append(name)
    return [(n, normalize_field_value(request_headers.get(n))) for n in names]


class Store(Protocol):
    def variants(self, key: str) -> list[StoredResponse]: ...
    def put(self, key: str, entry: StoredResponse) -> None: ...
    def delete(self, key: str) -> int: ...
    def keys(self) -> list[str]: ...


class MemoryStore:
    """In-memory LRU over primary keys, with a cap on variants per key."""

    def __init__(self, max_keys: int = 1024, max_variants: int = 8):
        self.max_keys = max_keys
        self.max_variants = max_variants
        self._data: OrderedDict[str, list[StoredResponse]] = OrderedDict()
        self._lock = threading.Lock()

    def variants(self, key: str) -> list[StoredResponse]:
        with self._lock:
            entries = self._data.get(key)
            if entries is None:
                return []
            self._data.move_to_end(key)
            return list(entries)

    def put(self, key: str, entry: StoredResponse) -> None:
        with self._lock:
            entries = [e for e in self._data.get(key, []) if e.variant_key != entry.variant_key]
            entries.append(entry)
            self._data[key] = entries[-self.max_variants :]
            self._data.move_to_end(key)
            while len(self._data) > self.max_keys:
                self._data.popitem(last=False)

    def delete(self, key: str) -> int:
        with self._lock:
            return len(self._data.pop(key, []))

    def keys(self) -> list[str]:
        with self._lock:
            return list(self._data)


class SQLiteStore:
    """Persistent store; one row per (primary key, variant)."""

    def __init__(self, path: str = ":memory:", max_variants: int = 8):
        self.max_variants = max_variants
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock, self._conn:
            self._conn.execute(
                """CREATE TABLE IF NOT EXISTS responses (
                       key TEXT NOT NULL,
                       variant TEXT NOT NULL,
                       stored_at REAL NOT NULL,
                       data TEXT NOT NULL,
                       PRIMARY KEY (key, variant))"""
            )

    def variants(self, key: str) -> list[StoredResponse]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT data FROM responses WHERE key = ? ORDER BY stored_at", (key,)
            ).fetchall()
        return [StoredResponse.from_json(json.loads(r[0])) for r in rows]

    def put(self, key: str, entry: StoredResponse) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO responses (key, variant, stored_at, data) VALUES (?, ?, ?, ?)",
                (key, entry.variant_key, entry.response_time, json.dumps(entry.to_json())),
            )
            self._conn.execute(
                """DELETE FROM responses WHERE key = ? AND variant NOT IN (
                       SELECT variant FROM responses WHERE key = ?
                       ORDER BY stored_at DESC LIMIT ?)""",
                (key, key, self.max_variants),
            )

    def delete(self, key: str) -> int:
        with self._lock, self._conn:
            return self._conn.execute("DELETE FROM responses WHERE key = ?", (key,)).rowcount

    def keys(self) -> list[str]:
        with self._lock:
            return [r[0] for r in self._conn.execute("SELECT DISTINCT key FROM responses ORDER BY key")]

    def close(self) -> None:
        self._conn.close()
