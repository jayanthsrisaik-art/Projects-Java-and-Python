"""A key-value store that enforces fencing tokens.

For each key the store remembers the highest token it has *seen*. A request
carrying a lower token is rejected with :class:`StaleTokenError`.

Fencing only writes is not enough for read-modify-write: a stale holder can
read, the new holder can read the same value, and if the stale holder's write
lands before the new holder's first write, both increments are accepted and
one is lost. With ``fence_reads`` callers pass their token on reads too, the
read raises the key's high-water mark, and the stale write is rejected.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

_SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (
    key       TEXT PRIMARY KEY,
    value     TEXT,
    version   INTEGER NOT NULL DEFAULT 0,
    max_token INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS audit (
    seq      INTEGER PRIMARY KEY AUTOINCREMENT,
    at       REAL NOT NULL,
    op       TEXT NOT NULL,      -- read | write
    key      TEXT NOT NULL,
    token    INTEGER,
    writer   TEXT,
    accepted INTEGER NOT NULL,
    detail   TEXT
);
"""


class StaleTokenError(Exception):
    def __init__(self, key: str, token: int, max_token: int) -> None:
        super().__init__(f"stale fencing token {token} for {key!r}; highest seen is {max_token}")
        self.key = key
        self.token = token
        self.max_token = max_token


@dataclass(frozen=True)
class ReadResult:
    key: str
    value: Any
    version: int
    max_token: int


@dataclass(frozen=True)
class WriteResult:
    key: str
    version: int
    max_token: int


class FencedStore:
    def __init__(
        self,
        path: str = ":memory:",
        clock: Callable[[], float] = time.time,
        audit: bool = True,
    ) -> None:
        self._clock = clock
        self._audit = audit
        self._mutex = threading.Lock()
        self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._db.execute("PRAGMA busy_timeout = 5000")
        if path != ":memory:":
            self._db.execute("PRAGMA journal_mode = WAL")
        self._db.executescript(_SCHEMA)

    def _log(self, op: str, key: str, token, writer, accepted: bool, detail: str = "") -> None:
        if self._audit:
            self._db.execute(
                "INSERT INTO audit (at, op, key, token, writer, accepted, detail) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (self._clock(), op, key, token, writer, int(accepted), detail),
            )

    def _row(self, key: str):
        row = self._db.execute(
            "SELECT value, version, max_token FROM kv WHERE key = ?", (key,)
        ).fetchone()
        if row is None:
            self._db.execute("INSERT INTO kv (key, value, version, max_token) VALUES (?, NULL, 0, 0)", (key,))
            return None, 0, 0
        return row

    def read(self, key: str, token: Optional[int] = None, reader: Optional[str] = None) -> ReadResult:
        """Read a key. With a token, the read is fenced and raises the high-water mark."""
        with self._mutex:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                raw, version, max_token = self._row(key)
                if token is not None:
                    if token < max_token:
                        self._log("read", key, token, reader, False, f"max_token={max_token}")
                        self._db.execute("COMMIT")
                        raise StaleTokenError(key, token, max_token)
                    if token > max_token:
                        max_token = token
                        self._db.execute("UPDATE kv SET max_token = ? WHERE key = ?", (max_token, key))
                self._log("read", key, token, reader, True)
                self._db.execute("COMMIT")
            except StaleTokenError:
                raise
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return ReadResult(key, None if raw is None else json.loads(raw), version, max_token)

    def write(
        self,
        key: str,
        value: Any,
        token: Optional[int] = None,
        writer: Optional[str] = None,
        expected_version: Optional[int] = None,
    ) -> WriteResult:
        """Write a key. With a token, writes carrying a token lower than the highest seen are rejected.

        ``expected_version`` adds an optional compare-and-set check; a mismatch
        raises ``ValueError``.
        """
        encoded = json.dumps(value)
        with self._mutex:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                _, version, max_token = self._row(key)
                if token is not None and token < max_token:
                    self._log("write", key, token, writer, False, f"max_token={max_token}")
                    self._db.execute("COMMIT")
                    raise StaleTokenError(key, token, max_token)
                if expected_version is not None and expected_version != version:
                    self._log("write", key, token, writer, False, f"version={version}")
                    self._db.execute("COMMIT")
                    raise ValueError(f"version mismatch for {key!r}: expected {expected_version}, found {version}")
                if token is not None:
                    max_token = max(max_token, token)
                version += 1
                self._db.execute(
                    "UPDATE kv SET value = ?, version = ?, max_token = ? WHERE key = ?",
                    (encoded, version, max_token, key),
                )
                self._log("write", key, token, writer, True)
                self._db.execute("COMMIT")
            except (StaleTokenError, ValueError):
                raise
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
        return WriteResult(key, version, max_token)

    def audit_log(self, key: Optional[str] = None) -> list[dict]:
        with self._mutex:
            sql = "SELECT seq, at, op, key, token, writer, accepted, detail FROM audit"
            args: tuple = ()
            if key is not None:
                sql += " WHERE key = ?"
                args = (key,)
            rows = self._db.execute(sql + " ORDER BY seq", args).fetchall()
        cols = ["seq", "at", "op", "key", "token", "writer", "accepted", "detail"]
        return [dict(zip(cols, r)) for r in rows]

    def close(self) -> None:
        self._db.close()
