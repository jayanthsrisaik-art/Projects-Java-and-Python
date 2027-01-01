from cartsync.merge import format_hlc, materialize
from cartsync.protocol import BadRequest, MemoryBackend, handle_sync

import pytest

NOW = 1_767_258_000_000


def name_op(i, node="a", item=None, pt=NOW, value="milk"):
    return {"id": f"{node}:{i}", "item": item or f"{node}:1", "hlc": format_hlc(pt, i, node),
            "kind": "set", "field": "name", "value": value}


def test_push_pull_and_cursor():
    b = MemoryBackend()
    r = handle_sync(b, "L", {"client": "a", "since": 0, "ops": [name_op(1), name_op(2, value="oat milk")]}, NOW)
    assert r["accepted"] == ["a:1", "a:2"] and r["cursor"] == 2 and len(r["ops"]) == 2
    r2 = handle_sync(b, "L", {"client": "b", "since": 0, "ops": []}, NOW)
    assert materialize(r2["ops"])[0]["name"] == "oat milk"
    r3 = handle_sync(b, "L", {"client": "b", "since": r2["cursor"], "ops": []}, NOW)
    assert r3["ops"] == [] and r3["cursor"] == 2


def test_retry_after_lost_response_is_idempotent():
    b = MemoryBackend()
    req = {"client": "a", "since": 0, "ops": [name_op(1)]}
    handle_sync(b, "L", req, NOW)  # response lost
    r = handle_sync(b, "L", req, NOW + 5)
    assert r["accepted"] == ["a:1"] and r["rejected"] == []
    assert len(b.all_ops("L")) == 1


def test_same_id_different_body_is_rejected():
    b = MemoryBackend()
    handle_sync(b, "L", {"client": "a", "ops": [name_op(1)]}, NOW)
    r = handle_sync(b, "L", {"client": "a", "ops": [name_op(1, value="bread")]}, NOW)
    assert r["rejected"] == [{"id": "a:1", "reason": "id_conflict", "retry": False}]


def test_clock_ahead_rejected_as_retryable_with_server_time():
    b = MemoryBackend()
    r = handle_sync(b, "L", {"client": "a", "ops": [name_op(1, pt=NOW + 61_000), name_op(2, pt=NOW + 59_000)]}, NOW)
    assert r["accepted"] == ["a:2"]
    assert r["rejected"] == [{"id": "a:1", "reason": "clock_ahead", "retry": True}]
    assert r["server_time"] == NOW


def test_cannot_push_other_clients_ops_or_invalid_ops():
    b = MemoryBackend()
    bad = dict(name_op(2), value="")
    r = handle_sync(b, "L", {"client": "b", "ops": [name_op(1), bad, 42]}, NOW)
    assert [x["retry"] for x in r["rejected"]] == [False, False, False]
    assert r["accepted"] == [] and b.all_ops("L") == []


def test_paging():
    b = MemoryBackend()
    handle_sync(b, "L", {"client": "a", "ops": [name_op(i) for i in range(1, 8)]}, NOW, page=3)
    seen, since = [], 0
    while True:
        r = handle_sync(b, "L", {"client": "b", "since": since, "ops": []}, NOW, page=3)
        seen += [o["id"] for o in r["ops"]]
        since = r["cursor"]
        if not r["more"]:
            break
    assert seen == [f"a:{i}" for i in range(1, 8)]


def test_lists_are_isolated():
    b = MemoryBackend()
    handle_sync(b, "L1", {"client": "a", "ops": [name_op(1)]}, NOW)
    assert handle_sync(b, "L2", {"client": "a", "ops": []}, NOW)["ops"] == []


@pytest.mark.parametrize("req", [[], {"client": "bad id!"}, {"client": "a", "since": -1}, {"client": "a", "ops": "x"},
                                 {"client": "a", "since": True}])
def test_bad_requests(req):
    with pytest.raises(BadRequest):
        handle_sync(MemoryBackend(), "L", req, NOW)
