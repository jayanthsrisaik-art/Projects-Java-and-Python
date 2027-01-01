"""SQLite storage: lists and an append-only op log per list."""
from __future__ import annotations

import json
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager

from .merge import materialize
from .protocol import DEFAULT_MAX_AHEAD_MS, handle_sync

SCHEMA = """
CREATE TABLE IF NOT EXISTS lists (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    created_ms INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS ops (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    list_id TEXT NOT NULL REFERENCES lists(id),
    op_id TEXT NOT NULL,
    body TEXT NOT NULL,
    UNIQUE (list_id, op_id)
);
CREATE INDEX IF NOT EXISTS ops_list_seq ON ops (list_id, seq);
"""


class Store:
    def __init__(self, path: str = ":memory:", clock=None, max_ahead_ms: float = DEFAULT_MAX_AHEAD_MS):
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.execute("PRAGMA journal_mode=WAL") if path != ":memory:" else None
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)
        self.clock = clock or (lambda: int(time.time() * 1000))
        self.max_ahead_ms = max_ahead_ms
        self._lock = threading.Lock()

    @contextmanager
    def _tx(self):
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            self.conn.execute("COMMIT")

    # lists -----------------------------------------------------------
    def create_list(self, title: str) -> dict:
        lid = secrets.token_hex(6)
        with self._tx():
            self.conn.execute(
                "INSERT INTO lists (id, title, created_ms) VALUES (?, ?, ?)", (lid, title, self.clock())
            )
        return {"id": lid, "title": title}

    def get_list(self, list_id: str) -> dict | None:
        row = self.conn.execute("SELECT id, title FROM lists WHERE id = ?", (list_id,)).fetchone()
        return {"id": row[0], "title": row[1]} if row else None

    # Backend protocol (called inside a transaction) -------------------
    def get_op(self, list_id, op_id):
        row = self.conn.execute(
            "SELECT body FROM ops WHERE list_id = ? AND op_id = ?", (list_id, op_id)
        ).fetchone()
        return json.loads(row[0]) if row else None

    def insert_op(self, list_id, op):
        self.conn.execute(
            "INSERT INTO ops (list_id, op_id, body) VALUES (?, ?, ?)",
            (list_id, op["id"], json.dumps(op, sort_keys=True, ensure_ascii=False)),
        )

    def ops_since(self, list_id, since, limit):
        rows = self.conn.execute(
            "SELECT seq, body FROM ops WHERE list_id = ? AND seq > ? ORDER BY seq LIMIT ?",
            (list_id, since, limit),
        ).fetchall()
        return [(seq, json.loads(body)) for seq, body in rows]

    def cursor(self, list_id):
        row = self.conn.execute("SELECT MAX(seq) FROM ops WHERE list_id = ?", (list_id,)).fetchone()
        return row[0] or 0

    # high level --------------------------------------------------------
    def sync(self, list_id: str, req: dict) -> dict:
        with self._tx():
            return handle_sync(self, list_id, req, self.clock(), self.max_ahead_ms)

    def snapshot(self, list_id: str) -> dict:
        with self._lock:
            ops = [op for _, op in self.ops_since(list_id, 0, 10**9)]
            cursor = self.cursor(list_id)
        return {"items": materialize(ops), "cursor": cursor, "op_count": len(ops)}
