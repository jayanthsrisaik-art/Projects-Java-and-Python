"""SQLite persistence for exchanges, participants, exclusions and the sealed draw.

Privacy model
-------------
* The organizer token and every participant token are random secrets that are
  returned once and stored only as SHA-256 hashes.
* Participants join themselves through the exchange's join code, so the organizer
  never holds anyone else's token.
* No organizer endpoint returns who gives to whom. Participants see only their own
  recipient. (Whoever operates the server can still read the database.)

Every state change runs inside ``BEGIN IMMEDIATE`` so two concurrent draws,
joins or withdrawals cannot interleave.
"""

from __future__ import annotations

import hashlib
import random
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from typing import Callable, Iterator

from . import core

MAX_PARTICIPANTS = 200
MAX_NAME = 60
MAX_WISHLIST = 2000

SCHEMA = """
CREATE TABLE IF NOT EXISTS exchanges (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    budget TEXT NOT NULL DEFAULT '',
    mode TEXT NOT NULL CHECK (mode IN ('any', 'cycle')),
    join_code TEXT NOT NULL UNIQUE,
    organizer_hash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'drawn')),
    draw_method TEXT,
    drawn_at REAL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS participants (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exchange_id TEXT NOT NULL REFERENCES exchanges(id),
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    household TEXT NOT NULL DEFAULT '',
    token_hash TEXT NOT NULL UNIQUE,
    wishlist TEXT NOT NULL DEFAULT '',
    joined_at REAL NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    viewed_at REAL
);
CREATE UNIQUE INDEX IF NOT EXISTS participants_name
    ON participants(exchange_id, name_key) WHERE active = 1;
CREATE TABLE IF NOT EXISTS exclusions (
    exchange_id TEXT NOT NULL REFERENCES exchanges(id),
    giver_id INTEGER NOT NULL REFERENCES participants(id),
    receiver_id INTEGER NOT NULL REFERENCES participants(id),
    PRIMARY KEY (exchange_id, giver_id, receiver_id)
);
CREATE TABLE IF NOT EXISTS assignments (
    exchange_id TEXT NOT NULL REFERENCES exchanges(id),
    giver_id INTEGER NOT NULL REFERENCES participants(id),
    receiver_id INTEGER NOT NULL REFERENCES participants(id),
    updated_at REAL NOT NULL,
    changed INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (exchange_id, giver_id)
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    exchange_id TEXT NOT NULL REFERENCES exchanges(id),
    at REAL NOT NULL,
    kind TEXT NOT NULL,
    method TEXT,
    changed INTEGER NOT NULL DEFAULT 0
);
"""


class StoreError(Exception):
    def __init__(self, status: int, code: str, message: str, detail: dict | None = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.detail = detail or {}


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _clean_name(name: str) -> tuple[str, str]:
    name = " ".join((name or "").split())
    if not name:
        raise StoreError(422, "invalid_name", "Name must not be empty.")
    if len(name) > MAX_NAME:
        raise StoreError(422, "invalid_name", f"Name must be at most {MAX_NAME} characters.")
    return name, name.casefold()


def _clean_household(h: str | None) -> str:
    h = " ".join((h or "").split())
    if len(h) > MAX_NAME:
        raise StoreError(422, "invalid_household", f"Household must be at most {MAX_NAME} characters.")
    return h


class Store:
    def __init__(self, path: str = ":memory:", rng: random.Random | None = None,
                 clock: Callable[[], float] = time.time):
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        if path != ":memory:":
            self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.executescript(SCHEMA)
        self.rng = rng or random.SystemRandom()
        self.clock = clock
        self._lock = threading.RLock()  # one connection shared by worker threads

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            else:
                self.conn.execute("COMMIT")

    def health(self) -> dict:
        with self._lock:
            self.conn.execute("SELECT 1").fetchone()
            exchanges = self.conn.execute("SELECT COUNT(*) FROM exchanges").fetchone()[0]
        return {"status": "ok", "exchanges": exchanges}

    # ------------------------------------------------------------------ auth

    def _exchange(self, c: sqlite3.Connection, exchange_id: str) -> sqlite3.Row:
        row = c.execute("SELECT * FROM exchanges WHERE id = ?", (exchange_id,)).fetchone()
        if row is None:
            raise StoreError(404, "not_found", "Exchange not found.")
        return row

    def _organizer(self, c: sqlite3.Connection, exchange_id: str, token: str | None) -> sqlite3.Row:
        ex = self._exchange(c, exchange_id)
        if not token or not secrets.compare_digest(ex["organizer_hash"], _hash(token)):
            raise StoreError(403, "forbidden", "Organizer token missing or wrong.")
        return ex

    def _participant(self, c: sqlite3.Connection, token: str | None) -> sqlite3.Row:
        if not token:
            raise StoreError(401, "unauthorized", "Participant token missing.")
        row = c.execute("SELECT * FROM participants WHERE token_hash = ? AND active = 1",
                        (_hash(token),)).fetchone()
        if row is None:
            raise StoreError(401, "unauthorized", "Unknown or withdrawn participant token.")
        return row

    # --------------------------------------------------------------- helpers

    def _active(self, c: sqlite3.Connection, exchange_id: str) -> list[sqlite3.Row]:
        return c.execute("SELECT * FROM participants WHERE exchange_id = ? AND active = 1 ORDER BY id",
                         (exchange_id,)).fetchall()

    def _problem(self, c: sqlite3.Connection, exchange_id: str) -> tuple[core.Problem, list[int]]:
        people = self._active(c, exchange_id)
        ids = [p["id"] for p in people]
        pos = {pid: i for i, pid in enumerate(ids)}
        forbidden: set[tuple[int, int]] = set()
        for i, a in enumerate(people):
            for j, b in enumerate(people):
                if i != j and a["household"] and a["household"].casefold() == b["household"].casefold():
                    forbidden.add((i, j))
        for e in c.execute("SELECT giver_id, receiver_id FROM exclusions WHERE exchange_id = ?", (exchange_id,)):
            if e["giver_id"] in pos and e["receiver_id"] in pos:
                forbidden.add((pos[e["giver_id"]], pos[e["receiver_id"]]))
        return core.Problem(tuple(p["name"] for p in people), frozenset(forbidden)), ids

    def _current(self, c: sqlite3.Connection, exchange_id: str) -> dict[int, int]:
        return {r["giver_id"]: r["receiver_id"] for r in
                c.execute("SELECT giver_id, receiver_id FROM assignments WHERE exchange_id = ?", (exchange_id,))}

    def _write_assignment(self, c: sqlite3.Connection, exchange_id: str, ids: list[int],
                          assignment: list[int], before: dict[int, int], initial: bool) -> int:
        now = self.clock()
        after = {ids[g]: ids[r] for g, r in enumerate(assignment)}
        changed = 0
        for giver, receiver in after.items():
            if initial:
                c.execute("INSERT INTO assignments VALUES (?, ?, ?, ?, 0)", (exchange_id, giver, receiver, now))
            elif before.get(giver) != receiver:
                if giver in before:
                    changed += 1
                c.execute("""INSERT INTO assignments VALUES (?, ?, ?, ?, ?)
                             ON CONFLICT (exchange_id, giver_id) DO UPDATE
                             SET receiver_id = excluded.receiver_id, updated_at = excluded.updated_at,
                                 changed = excluded.changed""",
                          (exchange_id, giver, receiver, now, 1 if giver in before else 0))
                c.execute("UPDATE participants SET viewed_at = NULL WHERE id = ?", (giver,))
        return changed

    def _log(self, c: sqlite3.Connection, exchange_id: str, kind: str, method: str | None = None, changed: int = 0) -> None:
        c.execute("INSERT INTO events (exchange_id, at, kind, method, changed) VALUES (?, ?, ?, ?, ?)",
                  (exchange_id, self.clock(), kind, method, changed))

    def _pid(self, c: sqlite3.Connection, exchange_id: str, pid: int) -> sqlite3.Row:
        row = c.execute("SELECT * FROM participants WHERE id = ? AND exchange_id = ? AND active = 1",
                        (pid, exchange_id)).fetchone()
        if row is None:
            raise StoreError(404, "not_found", f"Participant {pid} not found.")
        return row

    # ------------------------------------------------------------ organizer

    def create_exchange(self, name: str, budget: str = "", mode: str = "any") -> dict:
        if mode not in core.MODES:
            raise StoreError(422, "invalid_mode", f"mode must be one of {core.MODES}.")
        name, _ = _clean_name(name)
        budget = " ".join((budget or "").split())[:40]
        exchange_id = secrets.token_hex(6)
        join_code = secrets.token_urlsafe(6)
        organizer_token = secrets.token_urlsafe(24)
        with self.tx() as c:
            c.execute("INSERT INTO exchanges (id, name, budget, mode, join_code, organizer_hash, created_at) "
                      "VALUES (?, ?, ?, ?, ?, ?, ?)",
                      (exchange_id, name, budget, mode, join_code, _hash(organizer_token), self.clock()))
            self._log(c, exchange_id, "created")
        return {"exchange_id": exchange_id, "join_code": join_code, "organizer_token": organizer_token}

    def admin_view(self, exchange_id: str, token: str | None) -> dict:
        with self.tx() as c:
            ex = self._organizer(c, exchange_id, token)
            people = self._active(c, exchange_id)
            problem, ids = self._problem(c, exchange_id)
            feas = core.check(problem, ex["mode"])
            excl = [dict(giver_id=r["giver_id"], receiver_id=r["receiver_id"]) for r in c.execute(
                "SELECT giver_id, receiver_id FROM exclusions WHERE exchange_id = ? ORDER BY giver_id, receiver_id",
                (exchange_id,))]
            events = [dict(r) for r in c.execute(
                "SELECT at, kind, method, changed FROM events WHERE exchange_id = ? ORDER BY id", (exchange_id,))]
        return {
            "exchange": self._exchange_public(ex),
            "join_code": ex["join_code"],
            "participants": [{
                "id": p["id"], "name": p["name"], "household": p["household"],
                "has_wishlist": bool(p["wishlist"].strip()),
                "viewed": p["viewed_at"] is not None,
            } for p in people],
            "exclusions": excl,
            "feasibility": feas,
            "events": events,
        }

    @staticmethod
    def _exchange_public(ex: sqlite3.Row) -> dict:
        return {"id": ex["id"], "name": ex["name"], "budget": ex["budget"], "mode": ex["mode"],
                "status": ex["status"], "draw_method": ex["draw_method"], "drawn_at": ex["drawn_at"]}

    def set_mode(self, exchange_id: str, token: str | None, mode: str) -> dict:
        if mode not in core.MODES:
            raise StoreError(422, "invalid_mode", f"mode must be one of {core.MODES}.")
        with self.tx() as c:
            ex = self._organizer(c, exchange_id, token)
            if ex["status"] != "open":
                raise StoreError(409, "already_drawn", "The mode cannot change after the draw.")
            c.execute("UPDATE exchanges SET mode = ? WHERE id = ?", (mode, exchange_id))
            problem, _ = self._problem(c, exchange_id)
            feas = core.check(problem, mode)
        return {"mode": mode, "feasibility": feas}

    def set_household(self, exchange_id: str, token: str | None, pid: int, household: str) -> dict:
        household = _clean_household(household)
        with self.tx() as c:
            ex = self._organizer(c, exchange_id, token)
            if ex["status"] != "open":
                raise StoreError(409, "already_drawn", "Households cannot change after the draw.")
            self._pid(c, exchange_id, pid)
            c.execute("UPDATE participants SET household = ? WHERE id = ?", (household, pid))
            problem, _ = self._problem(c, exchange_id)
            feas = core.check(problem, ex["mode"])
        return {"id": pid, "household": household, "feasibility": feas}

    def add_exclusion(self, exchange_id: str, token: str | None, giver_id: int, receiver_id: int,
                      both_ways: bool = False) -> dict:
        if giver_id == receiver_id:
            raise StoreError(422, "invalid_exclusion", "Nobody gives to themselves anyway.")
        with self.tx() as c:
            ex = self._organizer(c, exchange_id, token)
            if ex["status"] != "open":
                raise StoreError(409, "already_drawn", "Exclusions cannot change after the draw.")
            self._pid(c, exchange_id, giver_id)
            self._pid(c, exchange_id, receiver_id)
            pairs = [(giver_id, receiver_id)] + ([(receiver_id, giver_id)] if both_ways else [])
            for g, r in pairs:
                c.execute("INSERT OR IGNORE INTO exclusions VALUES (?, ?, ?)", (exchange_id, g, r))
            problem, _ = self._problem(c, exchange_id)
            feas = core.check(problem, ex["mode"])
        return {"added": len(pairs), "feasibility": feas}

    def remove_exclusion(self, exchange_id: str, token: str | None, giver_id: int, receiver_id: int) -> dict:
        with self.tx() as c:
            ex = self._organizer(c, exchange_id, token)
            if ex["status"] != "open":
                raise StoreError(409, "already_drawn", "Exclusions cannot change after the draw.")
            n = c.execute("DELETE FROM exclusions WHERE exchange_id = ? AND giver_id = ? AND receiver_id = ?",
                          (exchange_id, giver_id, receiver_id)).rowcount
        return {"removed": n}

    def draw(self, exchange_id: str, token: str | None) -> dict:
        with self.tx() as c:
            ex = self._organizer(c, exchange_id, token)
            if ex["status"] != "open":
                raise StoreError(409, "already_drawn", "This exchange has already been drawn.")
            problem, ids = self._problem(c, exchange_id)
            try:
                assignment, method = core.sample(problem, ex["mode"], random.Random(self.rng.random()))
            except core.Infeasible as exc:
                raise StoreError(422, "infeasible", exc.explanation["message"], exc.explanation) from None
            self._write_assignment(c, exchange_id, ids, assignment, {}, initial=True)
            c.execute("UPDATE exchanges SET status = 'drawn', draw_method = ?, drawn_at = ? WHERE id = ?",
                      (method, self.clock(), exchange_id))
            self._log(c, exchange_id, "drawn", method, 0)
        return {"status": "drawn", "method": method, "participants": problem.n}

    def withdraw(self, exchange_id: str, token: str | None, pid: int) -> dict:
        """Remove a participant. After the draw this repairs the assignment with the
        fewest changed givers (or splices the loop in cycle mode)."""
        with self.tx() as c:
            ex = self._organizer(c, exchange_id, token)
            self._pid(c, exchange_id, pid)
            if ex["status"] == "open":
                c.execute("DELETE FROM exclusions WHERE exchange_id = ? AND (giver_id = ? OR receiver_id = ?)",
                          (exchange_id, pid, pid))
                c.execute("DELETE FROM participants WHERE id = ?", (pid,))
                self._log(c, exchange_id, "withdrawn")
                return {"status": "open", "changed": 0, "method": None}
            before = self._current(c, exchange_id)
            c.execute("UPDATE participants SET active = 0 WHERE id = ?", (pid,))
            problem, ids = self._problem(c, exchange_id)
            pos = {p: i for i, p in enumerate(ids)}
            old = [pos.get(before.get(g, -1), -1) for g in ids]
            try:
                assignment, method = core.repair_withdrawal(problem, old, random.Random(self.rng.random()), ex["mode"])
            except core.Infeasible as exc:
                raise StoreError(422, "infeasible",
                                 "Withdrawing this person leaves no valid draw: " + exc.explanation["message"],
                                 exc.explanation) from None
            c.execute("DELETE FROM assignments WHERE exchange_id = ? AND giver_id = ?", (exchange_id, pid))
            # the giver who had the withdrawn person always counts as changed
            changed = self._write_assignment(c, exchange_id, ids, assignment, before, initial=False)
            self._log(c, exchange_id, "withdrawn", method, changed)
        return {"status": "drawn", "changed": changed, "method": method}

    # ---------------------------------------------------------- participant

    def join(self, join_code: str, name: str, household: str = "") -> dict:
        name, key = _clean_name(name)
        household = _clean_household(household)
        token = secrets.token_urlsafe(24)
        with self.tx() as c:
            ex = c.execute("SELECT * FROM exchanges WHERE join_code = ?", (join_code,)).fetchone()
            if ex is None:
                raise StoreError(404, "not_found", "Unknown join code.")
            if len(self._active(c, ex["id"])) >= MAX_PARTICIPANTS:
                raise StoreError(409, "full", f"An exchange holds at most {MAX_PARTICIPANTS} people.")
            if c.execute("SELECT 1 FROM participants WHERE exchange_id = ? AND name_key = ? AND active = 1",
                         (ex["id"], key)).fetchone():
                raise StoreError(409, "name_taken", f"Someone called {name!r} already joined. Add an initial.")
            cur = c.execute("INSERT INTO participants (exchange_id, name, name_key, household, token_hash, joined_at) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            (ex["id"], name, key, household, _hash(token), self.clock()))
            pid = cur.lastrowid
            method = None
            changed = 0
            if ex["status"] == "drawn":
                before = self._current(c, ex["id"])
                problem, ids = self._problem(c, ex["id"])
                pos = {p: i for i, p in enumerate(ids)}
                new = pos[pid]
                old = [pos[before[g]] if g in before else -1 for g in ids]
                try:
                    assignment, method = core.insert_late_joiner(problem, old, new,
                                                                 random.Random(self.rng.random()), ex["mode"])
                except core.Infeasible as exc:
                    raise StoreError(409, "cannot_join",
                                     "The draw already happened and there is no valid way to add you: "
                                     + exc.explanation["message"], exc.explanation) from None
                changed = self._write_assignment(c, ex["id"], ids, assignment, before, initial=False)
                self._log(c, ex["id"], "late_join", method, changed)
            else:
                self._log(c, ex["id"], "joined")
        return {"participant_id": pid, "token": token, "exchange_id": ex["id"], "late_join_method": method}

    def join_info(self, join_code: str) -> dict:
        with self.tx() as c:
            ex = c.execute("SELECT * FROM exchanges WHERE join_code = ?", (join_code,)).fetchone()
            if ex is None:
                raise StoreError(404, "not_found", "Unknown join code.")
            n = len(self._active(c, ex["id"]))
        return {"exchange": self._exchange_public(ex), "participants": n}

    def me(self, token: str | None) -> dict:
        with self.tx() as c:
            p = self._participant(c, token)
            ex = self._exchange(c, p["exchange_id"])
            recipient = None
            if ex["status"] == "drawn":
                a = c.execute("SELECT * FROM assignments WHERE exchange_id = ? AND giver_id = ?",
                              (ex["id"], p["id"])).fetchone()
                if a is not None:
                    r = c.execute("SELECT name, wishlist FROM participants WHERE id = ?",
                                  (a["receiver_id"],)).fetchone()
                    recipient = {"name": r["name"], "wishlist": r["wishlist"],
                                 "changed": bool(a["changed"]), "updated_at": a["updated_at"]}
                    if p["viewed_at"] is None:
                        c.execute("UPDATE participants SET viewed_at = ? WHERE id = ?", (self.clock(), p["id"]))
        return {
            "exchange": self._exchange_public(ex),
            "me": {"id": p["id"], "name": p["name"], "household": p["household"], "wishlist": p["wishlist"]},
            "recipient": recipient,
        }

    def set_wishlist(self, token: str | None, wishlist: str) -> dict:
        wishlist = (wishlist or "").strip()
        if len(wishlist) > MAX_WISHLIST:
            raise StoreError(422, "invalid_wishlist", f"Wishlist must be at most {MAX_WISHLIST} characters.")
        with self.tx() as c:
            p = self._participant(c, token)
            c.execute("UPDATE participants SET wishlist = ? WHERE id = ?", (wishlist, p["id"]))
        return {"wishlist": wishlist}

    def leave(self, token: str | None) -> dict:
        """A participant leaves before the draw. After the draw only the organizer
        can withdraw someone (so the repair is a deliberate decision)."""
        with self.tx() as c:
            p = self._participant(c, token)
            ex = self._exchange(c, p["exchange_id"])
            if ex["status"] != "open":
                raise StoreError(409, "already_drawn", "Ask the organizer to withdraw you after the draw.")
            c.execute("DELETE FROM exclusions WHERE exchange_id = ? AND (giver_id = ? OR receiver_id = ?)",
                      (ex["id"], p["id"], p["id"]))
            c.execute("DELETE FROM participants WHERE id = ?", (p["id"],))
            self._log(c, ex["id"], "left")
        return {"left": True}

    # ----------------------------------------------------------- test hooks

    def _assignment_names(self, exchange_id: str) -> dict[str, str]:
        """For tests and the CLI only: never exposed over HTTP."""
        rows = self.conn.execute(
            """SELECT g.name AS giver, r.name AS receiver FROM assignments a
               JOIN participants g ON g.id = a.giver_id JOIN participants r ON r.id = a.receiver_id
               WHERE a.exchange_id = ?""", (exchange_id,)).fetchall()
        return {row["giver"]: row["receiver"] for row in rows}
