"""SQLite storage for elections, single-use voter tokens and anonymous ballots.

Secrecy model (see README):

* Tokens are stored only as ``sha256(election_id | token)``.
* A ballot row holds a *receipt* and the ranking, nothing else. The receipt is
  ``HMAC(token, "receipt|" + election_id)``, so a database reader cannot link
  a token row to a ballot row without the plaintext token.
* The token row stores ``HMAC(token, "ballot|" + ranking)``: an identical retry
  (lost response) is answered with the same receipt, a different ranking with
  the same token is refused.
* Ballot tables are ``WITHOUT ROWID`` and keyed by receipt, so storage order
  does not reveal casting order.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator, Sequence

from .tabulate import Rules, simple_ballots, tabulate

SCHEMA = """
CREATE TABLE IF NOT EXISTS elections (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    candidates  TEXT NOT NULL,          -- JSON list, ballot order
    max_skips   INTEGER,                -- unused by web ballots, kept for the record
    seed        TEXT NOT NULL,          -- published tie-break lot seed
    admin_hash  TEXT NOT NULL,
    voters      INTEGER NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('open', 'closed')),
    created_at  REAL NOT NULL,
    closed_at   REAL
);
CREATE TABLE IF NOT EXISTS tokens (
    election_id  TEXT NOT NULL REFERENCES elections(id),
    token_hash   TEXT NOT NULL,
    ballot_check TEXT,                  -- NULL until used
    PRIMARY KEY (election_id, token_hash)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS ballots (
    election_id TEXT NOT NULL REFERENCES elections(id),
    receipt     TEXT NOT NULL,
    ranking     TEXT NOT NULL,          -- JSON list of candidate names
    PRIMARY KEY (election_id, receipt)
) WITHOUT ROWID;
"""

MAX_CANDIDATES = 20
MAX_VOTERS = 5000


class StoreError(Exception):
    status = 400


class NotFound(StoreError):
    status = 404


class BadToken(StoreError):
    status = 401


class Forbidden(StoreError):
    status = 403


class Conflict(StoreError):
    status = 409


class Invalid(StoreError):
    status = 422


@dataclass
class CastResult:
    receipt: str
    replayed: bool


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _hmac(key: str, msg: str) -> str:
    return hmac.new(key.encode(), msg.encode(), hashlib.sha256).hexdigest()


def receipt_for(election_id: str, token: str) -> str:
    h = _hmac(token, "receipt|" + election_id)[:16]
    return "-".join(h[i:i + 4] for i in range(0, 16, 4))


def token_hash(election_id: str, token: str) -> str:
    return _sha(election_id + "|" + token)


def canonical(ranking: Sequence[str]) -> str:
    return json.dumps(list(ranking), separators=(",", ":"), ensure_ascii=False)


def clean_candidates(names: Sequence[str]) -> list[str]:
    out = [n.strip() for n in names]
    if not 2 <= len(out) <= MAX_CANDIDATES:
        raise Invalid(f"between 2 and {MAX_CANDIDATES} candidates are required")
    if any(not n or len(n) > 80 for n in out):
        raise Invalid("candidate names must be 1-80 characters")
    if len({n.casefold() for n in out}) != len(out):
        raise Invalid("candidate names must be unique (case-insensitive)")
    return out


def check_ranking(ranking: Sequence[str], candidates: Sequence[str]) -> list[str]:
    if not isinstance(ranking, (list, tuple)) or not ranking:
        raise Invalid("rank at least one candidate")
    known = set(candidates)
    for name in ranking:
        if name not in known:
            raise Invalid(f"unknown candidate {name!r}")
    if len(set(ranking)) != len(ranking):
        raise Invalid("each candidate may be ranked only once")
    return list(ranking)


class Store:
    def __init__(self, path: str) -> None:
        self.path = path
        with self._conn() as c:
            c.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10, isolation_level=None,
                               check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = self._connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _write(self) -> Iterator[sqlite3.Connection]:
        """One BEGIN IMMEDIATE transaction: the write lock is taken up front,
        so a check made inside it cannot be invalidated before COMMIT."""
        with self._conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")

    # -- elections -----------------------------------------------------------
    def create(self, title: str, candidates: Sequence[str], voters: int,
               seed: str | None = None) -> dict:
        title = title.strip()
        if not 1 <= len(title) <= 120:
            raise Invalid("title must be 1-120 characters")
        cands = clean_candidates(candidates)
        if not 1 <= voters <= MAX_VOTERS:
            raise Invalid(f"voters must be between 1 and {MAX_VOTERS}")
        eid = secrets.token_urlsafe(6)
        admin_key = secrets.token_urlsafe(24)
        tokens = [secrets.token_urlsafe(16) for _ in range(voters)]
        seed = seed or secrets.token_hex(8)
        with self._write() as c:
            c.execute(
                "INSERT INTO elections (id, title, candidates, max_skips, seed, admin_hash,"
                " voters, status, created_at) VALUES (?,?,?,?,?,?,?,'open',?)",
                (eid, title, json.dumps(cands), None, seed, _sha(admin_key), voters, time.time()))
            c.executemany("INSERT INTO tokens (election_id, token_hash) VALUES (?, ?)",
                          [(eid, token_hash(eid, t)) for t in tokens])
        return {"id": eid, "admin_key": admin_key, "tokens": tokens}

    def _row(self, c: sqlite3.Connection, eid: str) -> sqlite3.Row:
        row = c.execute("SELECT * FROM elections WHERE id = ?", (eid,)).fetchone()
        if row is None:
            raise NotFound("no such election")
        return row

    def info(self, eid: str) -> dict:
        with self._conn() as c:
            row = self._row(c, eid)
            cast = c.execute("SELECT COUNT(*) FROM ballots WHERE election_id = ?",
                             (eid,)).fetchone()[0]
        return {"id": row["id"], "title": row["title"],
                "candidates": json.loads(row["candidates"]),
                "status": row["status"], "voters": row["voters"], "ballots_cast": cast,
                "tiebreak_seed": row["seed"]}

    def close(self, eid: str, admin_key: str) -> dict:
        with self._write() as c:
            row = self._row(c, eid)
            if not hmac.compare_digest(row["admin_hash"], _sha(admin_key or "")):
                raise Forbidden("wrong admin key")
            if row["status"] == "open":
                c.execute("UPDATE elections SET status='closed', closed_at=? WHERE id=?",
                          (time.time(), eid))
        return self.info(eid)

    # -- voting --------------------------------------------------------------
    def cast(self, eid: str, token: str, ranking: Sequence[str]) -> CastResult:
        if not token:
            raise BadToken("missing voter token")
        th = token_hash(eid, token)
        with self._write() as c:
            row = self._row(c, eid)
            ranking = check_ranking(ranking, json.loads(row["candidates"]))
            if row["status"] != "open":
                raise Conflict("voting is closed")
            trow = c.execute(
                "SELECT ballot_check FROM tokens WHERE election_id=? AND token_hash=?",
                (eid, th)).fetchone()
            if trow is None:
                raise BadToken("unknown voter token")
            check = _hmac(token, "ballot|" + canonical(ranking))
            receipt = receipt_for(eid, token)
            if trow["ballot_check"] is not None:
                if hmac.compare_digest(trow["ballot_check"], check):
                    return CastResult(receipt, replayed=True)
                raise Conflict("this token has already been used for a different ballot")
            c.execute("UPDATE tokens SET ballot_check=? WHERE election_id=? AND token_hash=?",
                      (check, eid, th))
            c.execute("INSERT INTO ballots (election_id, receipt, ranking) VALUES (?,?,?)",
                      (eid, receipt, canonical(ranking)))
        return CastResult(receipt, replayed=False)

    # -- results -------------------------------------------------------------
    def ballots(self, eid: str) -> list[dict]:
        with self._conn() as c:
            row = self._row(c, eid)
            if row["status"] != "closed":
                raise Conflict("ballots are published after voting closes")
            rows = c.execute("SELECT receipt, ranking FROM ballots WHERE election_id=?"
                             " ORDER BY receipt", (eid,)).fetchall()
        return [{"receipt": r["receipt"], "ranking": json.loads(r["ranking"])} for r in rows]

    def results(self, eid: str) -> dict:
        info = self.info(eid)
        published = self.ballots(eid)
        res = tabulate(simple_ballots(b["ranking"] for b in published),
                       info["candidates"], Rules(max_skips=None, tiebreak_seed=info["tiebreak_seed"]))
        out = res.to_dict()
        out["election"] = info
        return out
