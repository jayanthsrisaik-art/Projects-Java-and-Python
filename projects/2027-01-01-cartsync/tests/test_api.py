import threading

from fastapi.testclient import TestClient

from cartsync.api import create_app
from cartsync.merge import format_hlc
from cartsync.protocol import MemoryBackend, handle_sync
from cartsync.store import Store

NOW = 1_767_258_000_000


def make(tmp_path=None):
    store = Store(str(tmp_path / "t.db") if tmp_path else ":memory:", clock=lambda: NOW)
    return TestClient(create_app(store)), store


def op(node, i, item, pt=NOW, **body):
    return {"id": f"{node}:{i}", "item": item, "hlc": format_hlc(pt, i, node), **body}


def test_two_phones_sync_through_the_api(tmp_path):
    c, _ = make(tmp_path)
    lid = c.post("/api/lists", json={"title": "Weekend"}).json()["id"]
    a = c.post(f"/api/lists/{lid}/sync", json={"client": "ana", "since": 0, "ops": [
        op("ana", 1, "ana:1", kind="set", field="name", value="milk"),
        op("ana", 2, "ana:1", kind="add", delta=1)]}).json()
    assert a["accepted"] == ["ana:1", "ana:2"]
    b = c.post(f"/api/lists/{lid}/sync", json={"client": "ben", "since": 0, "ops": [
        op("ben", 1, "ana:1", pt=NOW - 5, kind="add", delta=1)]}).json()
    assert [o["id"] for o in b["ops"]] == ["ana:1", "ana:2", "ben:1"]
    snap = c.get(f"/api/lists/{lid}").json()
    assert snap["title"] == "Weekend" and snap["items"] == [
        {"id": "ana:1", "name": "milk", "note": "", "qty": 2, "checked": False}]
    # incremental pull from ana's cursor returns only ben's op
    a2 = c.post(f"/api/lists/{lid}/sync", json={"client": "ana", "since": a["cursor"], "ops": []}).json()
    assert [o["id"] for o in a2["ops"]] == ["ben:1"]


def test_errors():
    c, _ = make()
    assert c.get("/api/lists/nope").status_code == 404
    assert c.post("/api/lists/nope/sync", json={"client": "a"}).status_code == 404
    lid = c.post("/api/lists", json={"title": "x"}).json()["id"]
    assert c.post(f"/api/lists/{lid}/sync", json={"client": "a b"}).status_code == 422
    assert c.post("/api/lists", json={"title": ""}).status_code == 422
    r = c.post(f"/api/lists/{lid}/sync", json={"client": "a", "ops": [op("a", 1, "a:1", kind="add", delta=0)]}).json()
    assert r["rejected"][0]["retry"] is False


def test_sqlite_and_memory_backends_agree():
    _, store = make()
    lid = store.create_list("x")["id"]
    mem = MemoryBackend()
    reqs = [
        {"client": "a", "since": 0, "ops": [op("a", 1, "a:1", kind="set", field="name", value="tea"),
                                            op("a", 2, "a:1", pt=NOW + 120_000, kind="add", delta=1)]},
        {"client": "b", "since": 0, "ops": [op("b", 1, "a:1", kind="set", field="note", value="green")]},
        {"client": "a", "since": 1, "ops": [op("a", 1, "a:1", kind="set", field="name", value="tea")]},
        {"client": "a", "since": 0, "ops": [op("a", 1, "a:1", kind="set", field="name", value="coffee")]},
    ]
    for req in reqs:
        r1 = store.sync(lid, req)
        r2 = handle_sync(mem, "L", req, NOW)
        for k in ("accepted", "rejected", "ops", "more"):
            assert r1[k] == r2[k], k


def test_concurrent_pushes_keep_cursor_gap_free(tmp_path):
    """Many threads push at once; a reader that pages by cursor must see every op exactly once."""
    c, store = make(tmp_path)
    lid = store.create_list("x")["id"]

    def push(node):
        for i in range(1, 21):
            store.sync(lid, {"client": node, "ops": [op(node, i, f"{node}:1", kind="add", delta=1)]})

    threads = [threading.Thread(target=push, args=(f"n{k}",)) for k in range(6)]
    seen, since = [], 0
    for t in threads:
        t.start()
    while True:
        r = store.sync(lid, {"client": "reader", "since": since, "ops": []})
        seen += [o["id"] for o in r["ops"]]
        since = r["cursor"]
        if not any(t.is_alive() for t in threads) and not r["ops"]:
            break
    assert len(seen) == len(set(seen)) == 120


def test_serves_ui():
    c, _ = make()
    r = c.get("/")
    assert r.status_code == 200 and "cartsync" in r.text
