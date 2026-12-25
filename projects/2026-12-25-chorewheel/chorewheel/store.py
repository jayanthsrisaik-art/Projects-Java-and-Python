"""SQLite persistence for one household."""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import date
from typing import Iterator, Optional

from .core import Assignment, Away, Chore, House, Key, Member, Record

SCHEMA = """
CREATE TABLE IF NOT EXISTS members (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    share REAL NOT NULL CHECK (share > 0),
    joined TEXT,
    left_on TEXT
);
CREATE TABLE IF NOT EXISTS chores (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    minutes INTEGER NOT NULL CHECK (minutes > 0),
    every_days INTEGER NOT NULL CHECK (every_days >= 1),
    start TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chore_exclusions (
    chore_id INTEGER NOT NULL REFERENCES chores(id) ON DELETE CASCADE,
    member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE CASCADE,
    PRIMARY KEY (chore_id, member_id)
);
CREATE TABLE IF NOT EXISTS aways (
    id INTEGER PRIMARY KEY,
    member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE CASCADE,
    start TEXT NOT NULL,
    end TEXT NOT NULL,
    CHECK (end >= start)
);
CREATE TABLE IF NOT EXISTS records (
    chore_id INTEGER NOT NULL REFERENCES chores(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('done', 'skipped')),
    assignee INTEGER,
    done_by INTEGER REFERENCES members(id),
    PRIMARY KEY (chore_id, day)
);
CREATE TABLE IF NOT EXISTS pins (
    chore_id INTEGER NOT NULL REFERENCES chores(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    member_id INTEGER NOT NULL REFERENCES members(id) ON DELETE CASCADE,
    PRIMARY KEY (chore_id, day)
);
CREATE TABLE IF NOT EXISTS swaps (
    id INTEGER PRIMARY KEY,
    chore_id INTEGER NOT NULL REFERENCES chores(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    from_member INTEGER NOT NULL REFERENCES members(id) ON DELETE CASCADE,
    to_member INTEGER NOT NULL REFERENCES members(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted', 'declined'))
);
CREATE TABLE IF NOT EXISTS plan_cache (
    chore_id INTEGER NOT NULL REFERENCES chores(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    assignee INTEGER,
    PRIMARY KEY (chore_id, day)
);
"""


class Store:
    def __init__(self, path: str):
        self.path = path
        db = self.connect()
        try:
            db.executescript(SCHEMA)
        finally:
            db.close()

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, isolation_level=None, check_same_thread=False)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA busy_timeout = 5000")
        return db

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """One write transaction (BEGIN IMMEDIATE) so check-then-write is atomic."""
        db = self.connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.execute("COMMIT")
        except BaseException:
            if db.in_transaction:
                db.execute("ROLLBACK")
            raise
        finally:
            db.close()

    # ------------------------------------------------------------ reads
    @staticmethod
    def load_house(db: sqlite3.Connection) -> House:
        def d(v):
            return date.fromisoformat(v) if v else None

        members = [Member(r["id"], r["name"], r["share"], d(r["joined"]), d(r["left_on"]))
                   for r in db.execute("SELECT * FROM members ORDER BY id")]
        excl: dict[int, set[int]] = {}
        for r in db.execute("SELECT chore_id, member_id FROM chore_exclusions"):
            excl.setdefault(r["chore_id"], set()).add(r["member_id"])
        chores = [Chore(r["id"], r["name"], r["minutes"], r["every_days"], date.fromisoformat(r["start"]),
                        frozenset(excl.get(r["id"], ())))
                  for r in db.execute("SELECT * FROM chores ORDER BY id")]
        aways = [Away(r["member_id"], date.fromisoformat(r["start"]), date.fromisoformat(r["end"]))
                 for r in db.execute("SELECT * FROM aways ORDER BY start, id")]
        return House(members, chores, aways)

    @staticmethod
    def records(db: sqlite3.Connection) -> list[Record]:
        return [Record(r["chore_id"], date.fromisoformat(r["day"]), r["status"], r["assignee"], r["done_by"])
                for r in db.execute("SELECT * FROM records ORDER BY day, chore_id")]

    @staticmethod
    def pins(db: sqlite3.Connection) -> dict[Key, int]:
        return {(r["chore_id"], date.fromisoformat(r["day"])): r["member_id"]
                for r in db.execute("SELECT * FROM pins")}

    @staticmethod
    def cached_plan(db: sqlite3.Connection) -> dict[Key, Optional[int]]:
        return {(r["chore_id"], date.fromisoformat(r["day"])): r["assignee"]
                for r in db.execute("SELECT * FROM plan_cache")}

    @staticmethod
    def save_plan(db: sqlite3.Connection, start: date, plan: list[Assignment]) -> None:
        db.execute("DELETE FROM plan_cache WHERE day >= ?", (start.isoformat(),))
        db.executemany(
            "INSERT OR REPLACE INTO plan_cache (chore_id, day, assignee) VALUES (?, ?, ?)",
            [(a.chore_id, a.day.isoformat(), a.assignee) for a in plan],
        )
