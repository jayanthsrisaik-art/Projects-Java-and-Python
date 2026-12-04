"""Baseline for the benchmark: the usual check-then-insert vote handler.

It reads "has this token voted?", then inserts the ballot and marks the token
in autocommit mode, so two requests carrying the same token can both pass the
check. ``gap`` widens the window the way a slow request would.
"""

from __future__ import annotations

import time

from .store import Store, _hmac, canonical, receipt_for, token_hash


def naive_cast(store: Store, eid: str, token: str, ranking: list[str], gap: float = 0.0) -> bool:
    th = token_hash(eid, token)
    conn = store._connect()
    try:
        row = conn.execute("SELECT ballot_check FROM tokens WHERE election_id=? AND token_hash=?",
                           (eid, th)).fetchone()
        if row is None or row["ballot_check"] is not None:
            return False
        if gap:
            time.sleep(gap)
        # receipt made unique per request so the primary key does not hide the bug
        receipt = receipt_for(eid, token) + "-" + str(time.perf_counter_ns())
        conn.execute("INSERT INTO ballots (election_id, receipt, ranking) VALUES (?,?,?)",
                     (eid, receipt, canonical(ranking)))
        conn.execute("UPDATE tokens SET ballot_check=? WHERE election_id=? AND token_hash=?",
                     (_hmac(token, "ballot|" + canonical(ranking)), eid, th))
        return True
    finally:
        conn.close()
