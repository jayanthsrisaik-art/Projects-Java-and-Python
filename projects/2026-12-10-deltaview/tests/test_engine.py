import json
import math
import random

import pytest

from deltaview.changes import changes_from_dicts
from deltaview.engine import Engine, EngineError
from deltaview.spec import parse_spec
from oracle import evaluate

# Composite keys on both sides, REAL and TEXT arguments, NULLs, left + inner
# joins, IN / range / null predicates, and a global (no GROUP BY) view.
RSPEC = parse_spec({
    "tables": {
        "d": {"key": ["k1", "k2"], "columns": {"k1": "INTEGER", "k2": "TEXT", "cat": "TEXT", "w": "REAL"}},
        "f": {"key": ["id", "part"], "columns": {"id": "INTEGER", "part": "TEXT", "k1": "INTEGER", "k2": "TEXT",
                                                  "x": "INTEGER", "y": "REAL", "tag": "TEXT"}},
    },
    "views": [
        {"name": "v_left", "from": "f", "join": {"table": "d", "on": {"k1": "k1", "k2": "k2"}, "type": "left"},
         "group_by": ["d.cat", "f.tag"],
         "aggregates": {"n": ["count", "*"], "nx": ["count", "f.x"], "sx": ["sum", "f.x"], "ax": ["avg", "f.x"],
                        "mnx": ["min", "f.x"], "mxx": ["max", "f.x"], "dx": ["count_distinct", "f.x"],
                        "sy": ["sum", "f.y"], "mny": ["min", "f.y"], "mxtag": ["max", "f.tag"],
                        "sw": ["sum", "d.w"]}},
        {"name": "v_inner", "from": "f", "join": {"table": "d", "on": {"k2": "k2", "k1": "k1"}, "type": "inner"},
         "where": [["f.x", ">=", 3], ["d.cat", "in", ["a", "b"]], ["f.tag", "not_null"]],
         "group_by": ["d.cat"],
         "aggregates": {"n": ["count", "*"], "ay": ["avg", "f.y"], "dtag": ["count_distinct", "f.tag"],
                        "maxw": ["max", "d.w"]}},
        {"name": "v_global", "from": "f", "where": [["f.y", "is_null"]],
         "aggregates": {"n": ["count", "*"], "sx": ["sum", "f.x"], "mx": ["max", "f.x"]}},
    ],
})


def maybe(rng, v, p=0.15):
    return None if rng.random() < p else v


def drow(rng, k1, k2):
    return {"k1": k1, "k2": k2, "cat": maybe(rng, rng.choice("abc")), "w": maybe(rng, round(rng.uniform(0, 5), 2))}


def frow(rng, i, part):
    return {"id": i, "part": part, "k1": maybe(rng, rng.randrange(4), 0.05), "k2": rng.choice(["p", "q"]),
            "x": maybe(rng, rng.randrange(8)), "y": maybe(rng, round(rng.uniform(-3, 3), 1), 0.25),
            "tag": maybe(rng, rng.choice(["t1", "t2", "t3"]))}


def random_batch(rng, n):
    out = []
    for _ in range(n):
        r = rng.random()
        if r < 0.25:
            k1, k2 = rng.randrange(5), rng.choice(["p", "q"])
            if rng.random() < 0.2:
                out.append({"table": "d", "op": "delete", "key": {"k1": k1, "k2": k2}})
            else:
                out.append({"table": "d", "op": "upsert", "row": drow(rng, k1, k2)})
        else:
            i, part = rng.randrange(40), rng.choice(["A", "B"])  # small key space -> repeats within a batch
            if rng.random() < 0.25:
                out.append({"table": "f", "op": "delete", "key": {"id": i, "part": part}})
            else:
                out.append({"table": "f", "op": "upsert", "row": frow(rng, i, part)})
    return out


def apply_to_model(model, batch):
    for ch in batch:
        t = RSPEC.tables[ch["table"]]
        if ch["op"] == "delete":
            model[ch["table"]].pop(tuple(ch["key"][k] for k in t.key), None)
        else:
            model[ch["table"]][tuple(ch["row"][k] for k in t.key)] = dict(ch["row"])


def assert_matches_oracle(eng, model):
    for v in RSPEC.views:
        expected = evaluate(RSPEC, v, model)
        got = {tuple(r[g.name] for g in v.group_by): r for r in eng.rows(v.name)}
        assert set(got) == set(expected), v.name
        for g, exp in expected.items():
            for name, val in exp.items():
                have = got[g][name]
                if isinstance(val, float) or isinstance(have, float):
                    assert have is not None and math.isclose(have, val, rel_tol=1e-9, abs_tol=1e-9), (v.name, g, name)
                else:
                    assert have == val, (v.name, g, name, have, val)


@pytest.mark.parametrize("strategy", ["ivm", "full"])
@pytest.mark.parametrize("seed", range(25))
def test_random_batches_match_python_oracle(strategy, seed):
    rng = random.Random(seed)
    model = {"d": {}, "f": {}}
    eng = Engine.create(":memory:", RSPEC, strategy)
    init = random_batch(rng, 60)
    apply_to_model(model, init)
    eng.load_rows("d", list(model["d"].values()))
    eng.load_rows("f", list(model["f"].values()))
    eng.rebuild()
    assert_matches_oracle(eng, model)
    for _ in range(12):
        batch = random_batch(rng, rng.randrange(1, 30))
        eng.apply_batch(changes_from_dicts(batch, RSPEC))
        apply_to_model(model, batch)
        assert_matches_oracle(eng, model)
        assert eng.verify()["ok"]


# --------------------------------------------------------------- scenarios
SMALL = parse_spec({
    "tables": {
        "c": {"key": "cid", "columns": {"cid": "INTEGER", "region": "TEXT", "email": "TEXT"}},
        "o": {"key": "oid", "columns": {"oid": "INTEGER", "cid": "INTEGER", "amt": "INTEGER"}},
    },
    "views": [{"name": "by_region", "from": "o", "join": {"table": "c", "on": {"cid": "cid"}, "type": "left"},
               "group_by": ["c.region"],
               "aggregates": {"n": ["count", "*"], "total": ["sum", "o.amt"], "lo": ["min", "o.amt"],
                              "hi": ["max", "o.amt"]}}],
})


def up(table, **row):
    return {"table": table, "op": "upsert", "row": row}


def rm(table, **key):
    return {"table": table, "op": "delete", "key": key}


@pytest.fixture(params=["ivm", "full", "naive"])
def small(request):
    eng = Engine.create(":memory:", SMALL, request.param)
    eng.load_rows("c", [{"cid": 1, "region": "north", "email": "a"}, {"cid": 2, "region": "south", "email": "b"}])
    eng.load_rows("o", [{"oid": i, "cid": 1 + i % 2, "amt": 10 * i} for i in range(1, 7)])
    eng.rebuild()
    return eng


def apply(eng, *items, batch_id=None):
    return eng.apply_batch(changes_from_dicts(items, SMALL), batch_id)


def region(eng, name):
    return {r["region"]: r for r in eng.rows("by_region")}.get(name)


def test_deleting_current_minimum_recovers_next_minimum(small):
    assert region(small, "south")["lo"] == 10  # orders 1,3,5 -> 10,30,50
    apply(small, rm("o", oid=1))
    if small.strategy == "naive":
        assert region(small, "south")["lo"] == 10  # append-only never forgets
        assert not small.verify()["ok"]
    else:
        assert region(small, "south")["lo"] == 30
        assert region(small, "south")["n"] == 2
        assert small.verify()["ok"]


def test_dimension_move_relocates_all_its_facts(small):
    apply(small, up("c", cid=1, region="south", email="a"))
    rows = small.rows("by_region")
    if small.strategy == "naive":
        assert not small.verify()["ok"]
    else:
        assert [(r["region"], r["n"], r["total"]) for r in rows] == [("south", 6, 210)]


def test_dimension_delete_moves_facts_to_null_group_under_left_join(small):
    apply(small, rm("c", cid=2))
    if small.strategy != "naive":
        assert region(small, None)["n"] == 3
        assert small.verify()["ok"]


def test_irrelevant_dimension_update_touches_no_facts():
    eng = Engine.create(":memory:", SMALL, "ivm")
    eng.load_rows("c", [{"cid": 1, "region": "north", "email": "a"}])
    eng.load_rows("o", [{"oid": 1, "cid": 1, "amt": 5}])
    eng.rebuild()
    res = apply(eng, up("c", cid=1, region="north", email="changed"))
    assert res["views"]["by_region"]["affected_fact_rows"] == 0
    assert eng.verify()["ok"]


def test_insert_then_delete_in_same_batch_nets_to_nothing(small):
    before = small.rows("by_region")
    res = apply(small, up("o", oid=99, cid=1, amt=1), up("o", oid=99, cid=1, amt=2), rm("o", oid=99))
    assert res["net"]["o"] == 1
    assert small.rows("by_region") == before


def test_last_upsert_in_batch_wins(small):
    apply(small, up("o", oid=1, cid=2, amt=1000), up("o", oid=1, cid=1, amt=7))
    if small.strategy != "naive":
        assert small.verify()["ok"]
        assert region(small, "north")["lo"] == 7


def test_group_disappears_and_multiset_is_cleaned():
    eng = Engine.create(":memory:", SMALL, "ivm")
    eng.load_rows("c", [{"cid": 1, "region": "north", "email": "a"}])
    eng.load_rows("o", [{"oid": 1, "cid": 1, "amt": 5}, {"oid": 2, "cid": 1, "amt": 5}])
    eng.rebuild()
    apply(eng, rm("o", oid=1), rm("o", oid=2))
    assert eng.rows("by_region") == []
    assert eng.conn.execute('SELECT COUNT(*) FROM "_ms_by_region_0"').fetchone()[0] == 0
    assert eng.verify()["ok"]


def test_replayed_batch_is_skipped_and_changed_replay_refused(small):
    first = apply(small, up("o", oid=50, cid=1, amt=1), batch_id="b1")
    assert first["status"] == "applied"
    again = apply(small, up("o", oid=50, cid=1, amt=1), batch_id="b1")
    assert again["status"] == "skipped"
    with pytest.raises(EngineError, match="different content"):
        apply(small, up("o", oid=50, cid=1, amt=2), batch_id="b1")
    assert [b["batch_id"] for b in small.batches()] == ["b1"]


def test_failure_mid_batch_rolls_back_base_and_view(small, monkeypatch):
    base = small.conn.execute("SELECT * FROM o ORDER BY oid").fetchall()
    view = small.rows("by_region")

    def boom(*a, **k):
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(small, "_merge", boom)
    monkeypatch.setattr(small, "_rebuild_view", boom)
    with pytest.raises(RuntimeError):
        apply(small, up("o", oid=1, cid=1, amt=999), rm("o", oid=2))
    assert small.conn.execute("SELECT * FROM o ORDER BY oid").fetchall() == base
    assert small.rows("by_region") == view
    assert small.batches() == []


def test_corrupted_state_is_detected_by_verify(small):
    if small.strategy == "full":
        small.conn.execute('UPDATE "_mv_by_region" SET total = total + 1')
    else:
        small.conn.execute('UPDATE "_mv_by_region" SET total = total + 1, _s0 = _s0 + 1')
    rep = small.verify()
    assert not rep["ok"] and rep["views"]["by_region"]["n_wrong"] == 2


def test_negative_multiset_aborts_batch():
    eng = Engine.create(":memory:", SMALL, "ivm")
    eng.load_rows("c", [{"cid": 1, "region": "north", "email": "a"}])
    eng.load_rows("o", [{"oid": 1, "cid": 1, "amt": 5}])
    eng.rebuild()
    eng.conn.execute('DELETE FROM "_ms_by_region_0"')  # simulate lost helper state
    with pytest.raises(EngineError, match="negative"):
        apply(eng, rm("o", oid=1))
    assert eng.conn.execute("SELECT COUNT(*) FROM o").fetchone()[0] == 1  # rolled back


def test_open_restores_spec_and_strategy(tmp_path):
    path = tmp_path / "x.db"
    Engine.create(path, SMALL, "full").close()
    eng = Engine.open(path)
    assert eng.strategy == "full" and eng.spec.view("by_region").join.kind == "left"
    with pytest.raises(EngineError, match="already initialised"):
        Engine.create(path, SMALL)
    with pytest.raises(EngineError, match="does not exist"):
        Engine.open(tmp_path / "missing.db")


def test_bad_type_rejected_by_strict_tables():
    eng = Engine.create(":memory:", SMALL, "ivm")
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError):
        eng.load_rows("o", [{"oid": 1, "cid": 1, "amt": "lots"}])


def test_stats_are_json_serialisable(small):
    res = apply(small, up("o", oid=1, cid=2, amt=3))
    json.dumps(res)


def test_reopened_database_keeps_declaration_order(tmp_path):
    # Regression: storing the spec with sorted keys reordered aggregates on
    # reopen, which shifted the internal argument slots (_s0/_n0/_ms_*_j).
    from deltaview.synth import SPEC, Generator
    spec = parse_spec(SPEC)
    gen = Generator(30, 300, seed=3)
    eng = Engine.create(tmp_path / "r.db", spec, "ivm")
    eng.load_rows("customers", list(gen.customers.values()))
    eng.load_rows("orders", list(gen.orders.values()))
    eng.rebuild()
    eng.close()
    eng = Engine.open(tmp_path / "r.db")
    assert [a.name for a in eng.spec.view("segment_buyers").aggregates] == list(
        SPEC["views"][2]["aggregates"])
    eng.apply_batch(changes_from_dicts(gen.batch(200, dim_share=0.2), eng.spec))
    assert eng.verify()["ok"]
