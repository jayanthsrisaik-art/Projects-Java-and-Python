"""Lease lock service backed by SQLite.

Every grant of a lock issues a *fencing token*: an integer that is strictly
greater than every token previously issued for that lock name. Tokens are
persisted, so they keep increasing across restarts of the service.

Expiry is decided by the service's clock only. Clients never send timestamps.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

Clock = Callable[[], float]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS locks (
    name       TEXT PRIMARY KEY,
    owner      TEXT,              -- NULL when the lock is free
    token      INTEGER NOT NULL,  -- last token issued for this name; never decreases
    ttl        REAL,
    expires_at REAL
);
"""


@dataclass(frozen=True)
class Lease:
    name: str
    owner: str
    token: int
    ttl: float
    expires_at: float  # service clock


@dataclass(frozen=True)
class Denied:
    name: str
    holder: str
    retry_after: float  # seconds until the current lease expires (service clock)


@dataclass(frozen=True)
class LockStatus:
    name: str
    owner: Optional[str]
    token: int
    expires_at: Optional[float]
    held: bool


class LockService:
    """Lease locks with monotonically increasing fencing tokens.

    ``clock`` must be monotonic for the lifetime of the process. Because a
    monotonic clock does not survive a restart, opening an existing database
    with ``assume_clock_reset=True`` (the default) re-arms every held lease for
    its full TTL from *now*: the service cannot know how much of the old lease
    is left, so it waits the longest the old holder could still believe it
    holds the lock.
    """

    def __init__(
        self,
        path: str = ":memory:",
        clock: Clock = time.monotonic,
        assume_clock_reset: bool = True,
    ) -> None:
        self._clock = clock
        self._mutex = threading.Lock()
        self._db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self._db.execute("PRAGMA busy_timeout = 5000")
        if path != ":memory:":
            self._db.execute("PRAGMA journal_mode = WAL")
        self._db.executescript(_SCHEMA)
        if assume_clock_reset:
            now = self._clock()
            with self._tx():
                self._db.execute(
                    "UPDATE locks SET expires_at = ? + ttl WHERE owner IS NOT NULL",
                    (now,),
                )

    # -- helpers -----------------------------------------------------------
    class _Tx:
        def __init__(self, svc: "LockService") -> None:
            self.svc = svc

        def __enter__(self):
            self.svc._mutex.acquire()
            self.svc._db.execute("BEGIN IMMEDIATE")
            return self.svc._db

        def __exit__(self, exc_type, exc, tb):
            try:
                self.svc._db.execute("ROLLBACK" if exc_type else "COMMIT")
            finally:
                self.svc._mutex.release()
            return False

    def _tx(self) -> "LockService._Tx":
        return LockService._Tx(self)

    @staticmethod
    def _check(name: str, owner: str, ttl: float) -> None:
        if not name:
            raise ValueError("lock name must be non-empty")
        if not owner:
            raise ValueError("owner must be non-empty")
        if not (ttl > 0):
            raise ValueError("ttl must be positive")

    # -- API ---------------------------------------------------------------
    def acquire(self, name: str, owner: str, ttl: float) -> Lease | Denied:
        """Grant the lock if it is free or its lease has expired.

        If ``owner`` already holds an unexpired lease, the same lease (same
        token) is returned with a fresh expiry, so a client that lost the
        response to its first acquire can safely retry. This requires owner
        ids to be unique per client instance.
        """
        self._check(name, owner, ttl)
        with self._tx() as db:
            now = self._clock()
            row = db.execute(
                "SELECT owner, token, expires_at FROM locks WHERE name = ?", (name,)
            ).fetchone()
            if row is not None:
                cur_owner, token, expires_at = row
                if cur_owner is not None and expires_at > now:
                    if cur_owner == owner:
                        db.execute(
                            "UPDATE locks SET ttl = ?, expires_at = ? WHERE name = ?",
                            (ttl, now + ttl, name),
                        )
                        return Lease(name, owner, token, ttl, now + ttl)
                    return Denied(name, cur_owner, expires_at - now)
                new_token = token + 1
                db.execute(
                    "UPDATE locks SET owner = ?, token = ?, ttl = ?, expires_at = ? WHERE name = ?",
                    (owner, new_token, ttl, now + ttl, name),
                )
            else:
                new_token = 1
                db.execute(
                    "INSERT INTO locks (name, owner, token, ttl, expires_at) VALUES (?, ?, ?, ?, ?)",
                    (name, owner, new_token, ttl, now + ttl),
                )
            return Lease(name, owner, new_token, ttl, now + ttl)

    def renew(self, name: str, owner: str, token: int, ttl: float) -> Optional[Lease]:
        """Extend a lease that is still current and unexpired. Returns None otherwise."""
        self._check(name, owner, ttl)
        with self._tx() as db:
            now = self._clock()
            cur = db.execute(
                "UPDATE locks SET ttl = ?, expires_at = ? "
                "WHERE name = ? AND owner = ? AND token = ? AND expires_at > ?",
                (ttl, now + ttl, name, owner, token, now),
            )
            if cur.rowcount != 1:
                return None
            return Lease(name, owner, token, ttl, now + ttl)

    def release(self, name: str, owner: str, token: int) -> bool:
        """Free the lock only if (owner, token) is still the current lease.

        A stale holder therefore cannot release a lock that was re-granted to
        someone else, which is what a bare ``DELETE lock`` would do.
        """
        with self._tx() as db:
            cur = db.execute(
                "UPDATE locks SET owner = NULL, expires_at = NULL "
                "WHERE name = ? AND owner = ? AND token = ?",
                (name, owner, token),
            )
            return cur.rowcount == 1

    def status(self, name: str) -> LockStatus:
        with self._tx() as db:
            now = self._clock()
            row = db.execute(
                "SELECT owner, token, expires_at FROM locks WHERE name = ?", (name,)
            ).fetchone()
        if row is None:
            return LockStatus(name, None, 0, None, False)
        owner, token, expires_at = row
        held = owner is not None and expires_at is not None and expires_at > now
        return LockStatus(name, owner if held else None, token, expires_at if held else None, held)

    def now(self) -> float:
        return self._clock()

    def close(self) -> None:
        self._db.close()
