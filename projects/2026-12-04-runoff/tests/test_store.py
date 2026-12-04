import sqlite3
import threading

import pytest

from runoff.bench import race
from runoff.store import BadToken, Conflict, Forbidden, Invalid, NotFound, receipt_for


def make(store, voters=3):
    return store.create("Board seat", ["Ana", "Bo", "Cy"], voters, seed="s1")


def test_create_validates(store):
    with pytest.raises(Invalid):
        store.create("x", ["only"], 3)
    with pytest.raises(Invalid):
        store.create("x", ["A", "a"], 3)
    with pytest.raises(Invalid):
        store.create("x", ["A", "B"], 0)
    with pytest.raises(Invalid):
        store.create("   ", ["A", "B"], 2)


def test_tokens_and_admin_key_are_not_stored_in_plaintext(store, tmp_path):
    e = make(store)
    raw = open(store.path, "rb").read() + b"".join(
        p.read_bytes() for p in tmp_path.glob("t.db*"))
    for secret in e["tokens"] + [e["admin_key"]]:
        assert secret.encode() not in raw


def test_cast_and_replay_and_conflict(store):
    e = make(store)
    t = e["tokens"][0]
    r1 = store.cast(e["id"], t, ["Bo", "Ana"])
    assert not r1.replayed and r1.receipt == receipt_for(e["id"], t)
    r2 = store.cast(e["id"], t, ["Bo", "Ana"])   # lost response, client retries
    assert r2.replayed and r2.receipt == r1.receipt
    with pytest.raises(Conflict):
        store.cast(e["id"], t, ["Ana"])          # different ballot, same token
    assert store.info(e["id"])["ballots_cast"] == 1


@pytest.mark.parametrize("ranking", [[], ["Zed"], ["Ana", "Ana"]])
def test_bad_rankings(store, ranking):
    e = make(store)
    with pytest.raises(Invalid):
        store.cast(e["id"], e["tokens"][0], ranking)
    # a rejected ballot must not consume the token
    assert not store.cast(e["id"], e["tokens"][0], ["Ana"]).replayed


def test_bad_token_and_unknown_election(store):
    e = make(store)
    with pytest.raises(BadToken):
        store.cast(e["id"], "not-a-token", ["Ana"])
    with pytest.raises(BadToken):
        store.cast(e["id"], "", ["Ana"])
    other = make(store)
    with pytest.raises(BadToken):   # tokens are scoped to their election
        store.cast(e["id"], other["tokens"][0], ["Ana"])
    with pytest.raises(NotFound):
        store.cast("nope", e["tokens"][0], ["Ana"])


def test_close_requires_admin_key_and_stops_voting(store):
    e = make(store)
    store.cast(e["id"], e["tokens"][0], ["Ana"])
    with pytest.raises(Conflict):
        store.results(e["id"])                 # no running tallies while open
    with pytest.raises(Forbidden):
        store.close(e["id"], "wrong")
    assert store.close(e["id"], e["admin_key"])["status"] == "closed"
    assert store.close(e["id"], e["admin_key"])["status"] == "closed"   # idempotent
    with pytest.raises(Conflict):
        store.cast(e["id"], e["tokens"][1], ["Bo"])


def test_published_ballots_and_results(store):
    e = make(store, voters=5)
    rankings = [["Ana"], ["Ana"], ["Bo", "Cy"], ["Cy", "Bo"], ["Cy", "Bo"]]
    receipts = {store.cast(e["id"], t, r).receipt for t, r in zip(e["tokens"], rankings)}
    store.close(e["id"], e["admin_key"])
    pub = store.ballots(e["id"])
    assert {b["receipt"] for b in pub} == receipts
    assert sorted(map(tuple, (b["ranking"] for b in pub))) == sorted(map(tuple, rankings))
    res = store.results(e["id"])
    assert res["winner"] == "Cy" and res["plurality_winner"] is None
    assert res["election"]["ballots_cast"] == 5
    assert res["rules"]["tiebreak_seed"] == "s1"


def test_ballot_rows_do_not_reference_tokens(store):
    e = make(store)
    store.cast(e["id"], e["tokens"][0], ["Ana"])
    conn = sqlite3.connect(store.path)
    cols = [r[1] for r in conn.execute("PRAGMA table_info(ballots)")]
    assert cols == ["election_id", "receipt", "ranking"]
    receipt, = conn.execute("SELECT receipt FROM ballots").fetchone()
    tok_row = conn.execute("SELECT token_hash, ballot_check FROM tokens"
                           " WHERE ballot_check IS NOT NULL").fetchone()
    assert receipt.replace("-", "") not in "".join(tok_row)


def test_same_token_from_many_threads_counts_once(store):
    e = make(store, voters=1)
    results, errors = [], []

    def go(k):
        try:
            results.append(store.cast(e["id"], e["tokens"][0], [["Ana"], ["Bo"], ["Cy"]][k % 3]))
        except Conflict:
            errors.append(k)

    threads = [threading.Thread(target=go, args=(k,)) for k in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert store.info(e["id"])["ballots_cast"] == 1
    assert len([r for r in results if not r.replayed]) == 1


def test_race_store_vs_naive():
    assert race(10, 3, "store", gap=0.005)["extra_ballots"] == 0
    assert race(10, 3, "naive", gap=0.005)["extra_ballots"] > 0
