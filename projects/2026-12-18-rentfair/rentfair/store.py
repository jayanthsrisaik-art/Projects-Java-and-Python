"""SQLite persistence for households, sealed bids and results.

Tokens are random and stored only as SHA-256 hashes. Bids are visible to the
member who wrote them and to the solver, never to the organizer or other
members. Writes that depend on the household's status (submitting bids,
solving, reopening) run inside ``BEGIN IMMEDIATE`` so a bid cannot land after
the household was locked for solving.
"""
from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from fractions import Fraction

from . import core

SCHEMA = """
CREATE TABLE IF NOT EXISTS households (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    rent_cents INTEGER NOT NULL CHECK (rent_cents > 0),
    currency TEXT NOT NULL,
    admin_hash TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK (status IN ('open', 'solved')),
    created_at REAL NOT NULL,
    result_json TEXT
);
CREATE TABLE IF NOT EXISTS rooms (
    household_id TEXT NOT NULL REFERENCES households(id),
    idx INTEGER NOT NULL,
    name TEXT NOT NULL,
    PRIMARY KEY (household_id, idx)
);
CREATE TABLE IF NOT EXISTS members (
    household_id TEXT NOT NULL REFERENCES households(id),
    idx INTEGER NOT NULL,
    name TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    bids_json TEXT,
    submitted_at REAL,
    PRIMARY KEY (household_id, idx)
);
"""


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True)
class Principal:
    role: str  # "admin" | "member"
    member: int | None = None


class Store:
    def __init__(self, path: str = ":memory:"):
        self.path = path
        # One shared connection guarded by SQLite's own locking; check_same_thread
        # is off because FastAPI runs sync endpoints in a thread pool.
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        if path != ":memory:":
            self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.executescript(SCHEMA)
        self._lock = threading.Lock()

    @contextmanager
    def tx(self):
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            else:
                self.conn.execute("COMMIT")

    # ------------------------------------------------------------ creation
    def create(self, name: str, rent_cents: int, currency: str, rooms: list[str], members: list[str]):
        if len(rooms) != len(members):
            raise core.BidError("need exactly one room per housemate")
        if not 2 <= len(rooms) <= core.MAX_ROOMS:
            raise core.BidError(f"need between 2 and {core.MAX_ROOMS} rooms")
        if len(set(r.strip().lower() for r in rooms)) != len(rooms):
            raise core.BidError("room names must be distinct")
        if len(set(m.strip().lower() for m in members)) != len(members):
            raise core.BidError("housemate names must be distinct")
        hid = secrets.token_urlsafe(6)
        admin = secrets.token_urlsafe(18)
        tokens = [secrets.token_urlsafe(18) for _ in members]
        with self.tx() as c:
            c.execute(
                "INSERT INTO households VALUES (?,?,?,?,?, 'open', ?, NULL)",
                (hid, name, rent_cents, currency, _hash(admin), time.time()),
            )
            c.executemany("INSERT INTO rooms VALUES (?,?,?)", [(hid, i, r) for i, r in enumerate(rooms)])
            c.executemany(
                "INSERT INTO members (household_id, idx, name, token_hash) VALUES (?,?,?,?)",
                [(hid, i, m, _hash(t)) for i, (m, t) in enumerate(zip(members, tokens))],
            )
        return hid, admin, tokens

    # ------------------------------------------------------------ reads
    def authenticate(self, hid: str, token: str | None) -> Principal | None:
        if not token:
            return None
        h = _hash(token)
        with self._lock:
            return self._authenticate(hid, h)

    def _authenticate(self, hid: str, h: str) -> Principal | None:
        row = self.conn.execute("SELECT 1 FROM households WHERE id=? AND admin_hash=?", (hid, h)).fetchone()
        if row:
            return Principal("admin")
        row = self.conn.execute("SELECT idx FROM members WHERE household_id=? AND token_hash=?", (hid, h)).fetchone()
        if row:
            return Principal("member", row["idx"])
        return None

    def _household(self, c, hid):
        h = c.execute("SELECT * FROM households WHERE id=?", (hid,)).fetchone()
        if not h:
            raise NotFound(hid)
        rooms = [r["name"] for r in c.execute("SELECT name FROM rooms WHERE household_id=? ORDER BY idx", (hid,))]
        members = c.execute("SELECT * FROM members WHERE household_id=? ORDER BY idx", (hid,)).fetchall()
        return h, rooms, members

    def view(self, hid: str, who: Principal) -> dict:
        with self._lock:
            h, rooms, members = self._household(self.conn, hid)
        out = {
            "id": hid,
            "name": h["name"],
            "rent_cents": h["rent_cents"],
            "currency": h["currency"],
            "status": h["status"],
            "rooms": rooms,
            "members": [{"name": m["name"], "submitted": m["bids_json"] is not None} for m in members],
            "you": {"role": who.role, "member": who.member},
            "result": None,
        }
        result = json.loads(h["result_json"]) if h["result_json"] else None
        if result:
            out["result"] = result["public"]
        if who.role == "member":
            me = members[who.member]
            out["you"]["name"] = me["name"]
            out["you"]["bids_cents"] = json.loads(me["bids_json"]) if me["bids_json"] else None
            if result:
                out["you"]["explanation"] = result["private"][who.member]
        return out

    # ------------------------------------------------------------ writes
    def submit_bids(self, hid: str, member: int, bids: list[int]) -> None:
        with self.tx() as c:
            h, rooms, _ = self._household(c, hid)
            if h["status"] != "open":
                raise Conflict("bids are locked: the split has been computed (ask the organizer to reopen)")
            if not isinstance(bids, list) or len(bids) != len(rooms):
                raise core.BidError(f"expected {len(rooms)} values, one per room")
            # Same per-row rules as the solver: whole cents, >= 0, sum == rent.
            core.validate_bids([list(bids) for _ in rooms], h["rent_cents"])
            c.execute(
                "UPDATE members SET bids_json=?, submitted_at=? WHERE household_id=? AND idx=?",
                (json.dumps(bids), time.time(), hid, member),
            )

    def solve(self, hid: str) -> dict:
        with self.tx() as c:
            h, rooms, members = self._household(c, hid)
            if h["status"] != "open":
                raise Conflict("already solved; reopen to change bids")
            missing = [m["name"] for m in members if m["bids_json"] is None]
            if missing:
                raise Conflict("waiting for bids from: " + ", ".join(missing))
            bids = [json.loads(m["bids_json"]) for m in members]
            sol = core.solve(bids, h["rent_cents"])
            names = [m["name"] for m in members]
            result = build_result(bids, sol, rooms, names)
            c.execute(
                "UPDATE households SET status='solved', result_json=? WHERE id=?",
                (json.dumps(result), hid),
            )
            return result

    def reopen(self, hid: str) -> None:
        with self.tx() as c:
            h, _, _ = self._household(c, hid)
            if h["status"] == "open":
                raise Conflict("household is already open")
            c.execute("UPDATE households SET status='open', result_json=NULL WHERE id=?", (hid,))


def _fmt_fraction(f: Fraction) -> str:
    return str(f.numerator) if f.denominator == 1 else f"{f.numerator}/{f.denominator}"


def build_result(bids, sol: core.Solution, rooms: list[str], names: list[str]) -> dict:
    """Split the solution into a public part and one private part per member.

    The public part has the assignment and prices only: utilities would leak
    each member's bid for their own room.
    """
    n = len(bids)
    public = {
        "assignment": [
            {"member": i, "member_name": names[i], "room": sol.room_of[i], "room_name": rooms[sol.room_of[i]],
             "price_cents": sol.prices_cents[sol.room_of[i]]}
            for i in range(n)
        ],
        "prices_cents": sol.prices_cents,
        "exact_prices_cents": [_fmt_fraction(p) for p in sol.prices_exact],
        "max_envy_cents": sol.max_envy_cents,
        "warnings": sol.warnings,
    }
    private = []
    for i in range(n):
        rows = core.explain(bids, sol, i)
        for r in rows:
            r["room_name"] = rooms[r["room"]]
            r["occupant_name"] = names[r["occupant"]]
        private.append({"rows": rows, "your_surplus_cents": sol.utilities_cents[i]})
    return {"public": public, "private": private}
