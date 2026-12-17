from helpers import ev, fact
from treeroll import store
from treeroll.closure import build_closure

EVENTS = [
    ev("r", None, "2024-01-01"),
    ev("east", "r", "2024-01-01"),
    ev("west", "r", "2024-01-01"),
    ev("team", "east", "2024-01-01"),
    ev("old", "west", "2024-01-01"),
    ev("team", "west", "2024-03-01"),  # reorg: team moves east -> west
    ev("old", None, "2024-04-01", "retire"),
]
FACTS = [
    fact("team", "2024-01-15", 100),
    fact("team", "2024-03-15", 40),
    fact("old", "2024-02-10", 7),
    fact("old", "2024-05-01", 5),  # node retired: quarantined
    fact("ghost", "2024-01-20", 3),  # unknown node: quarantined
]


def db():
    res = build_closure(EVENTS)
    conn = store.connect()
    store.load(conn, res.rows, FACTS, EVENTS)
    return conn


def as_dict(rows):
    return {(n, p): v for n, p, v in rows}


def test_as_was_keeps_history_and_as_is_restates():
    conn = db()
    was = as_dict(store.rollup(conn, "was", grain="all"))
    assert was[("east", "all")] == 100 and was[("west", "all")] == 47
    assert was[("r", "all")] == 147
    is_ = as_dict(store.rollup(conn, "is", as_of="2024-06-01", grain="all"))
    assert is_[("west", "all")] == 140 and ("east", "all") not in is_
    # facts on 'old' (retired) and 'ghost' cannot be mapped to the June tree
    assert is_[(store.UNMAPPED, "all")] == 7 + 5 + 3
    monthly = as_dict(store.rollup(conn, "was", grain="month"))
    assert monthly[("east", "2024-01")] == 100 and monthly[("west", "2024-03")] == 40


def test_quarantine_lists_unattributable_facts():
    q = store.quarantined_facts(db())
    assert [(n, d) for _, n, d, _ in q] == [("old", "2024-05-01"), ("ghost", "2024-01-20")]


def test_naive_join_misattributes_moved_subtrees():
    naive = as_dict(store.naive_rollup(db()))
    # team's facts land under both of its historical parents
    assert naive[("east", "all")] == 140  # true as-was: 100
    assert naive[("west", "all")] == 152  # true as-was: 47
    # the root pair r->team kept depth 2, so it is one row and the root looks fine,
    # apart from the retired node's quarantined fact leaking in (true root: 147)
    assert naive[("r", "all")] == 152


def test_naive_join_double_counts_when_depth_changes():
    events = EVENTS + [ev("team", "r", "2024-06-01")]  # depth 2 -> 1: second r->team row
    facts = [fact("team", "2024-01-15", 100), fact("team", "2024-07-01", 10)]
    res = build_closure(events)
    conn = store.connect()
    store.load(conn, res.rows, facts, events)
    assert as_dict(store.naive_rollup(conn))[("r", "all")] == 2 * 110
    assert as_dict(store.rollup(conn, "was", grain="all"))[("r", "all")] == 110


def test_recursive_cte_matches_closure():
    conn = db()
    res = build_closure(EVENTS)
    for day in ("2024-01-01", "2024-02-29", "2024-03-01", "2024-04-01"):
        expected = {(r.ancestor, r.descendant, r.depth) for r in res.rows
                    if r.valid_from <= day < r.valid_to}
        assert store.ancestors_cte(conn, day) == expected


def test_connect_replaces_existing_db(tmp_path):
    path = tmp_path / "w.db"
    for _ in range(2):
        conn = store.connect(path)
        res = build_closure(EVENTS)
        store.load(conn, res.rows, FACTS, EVENTS)
        conn.close()
    conn = store.connect.__globals__["sqlite3"].connect(path)
    assert conn.execute("SELECT COUNT(*) FROM facts").fetchone()[0] == len(FACTS)
