import pytest

from fencelock.store import FencedStore, StaleTokenError


@pytest.fixture
def store():
    return FencedStore()


def test_unknown_key_reads_none(store):
    r = store.read("k")
    assert r.value is None and r.version == 0 and r.max_token == 0


def test_values_roundtrip_as_json(store):
    store.write("k", {"a": [1, 2]})
    assert store.read("k").value == {"a": [1, 2]}


def test_lower_token_write_is_rejected_equal_and_higher_accepted(store):
    store.write("k", 1, token=5)
    store.write("k", 2, token=5)
    with pytest.raises(StaleTokenError) as e:
        store.write("k", 3, token=4)
    assert e.value.max_token == 5
    store.write("k", 4, token=7)
    assert store.read("k").value == 4


def test_fenced_read_raises_high_water_mark(store):
    store.read("k", token=9)
    with pytest.raises(StaleTokenError):
        store.write("k", 1, token=8)
    with pytest.raises(StaleTokenError):
        store.read("k", token=3)


def test_unfenced_calls_ignore_tokens(store):
    store.write("k", 1, token=10)
    store.write("k", 2)  # no token: not checked
    assert store.read("k").value == 2


def _rmw_interleaving(store, fence_reads):
    """Stale holder A (token 1) and new holder B (token 2) both read 0;
    A's write lands first. Returns (acked increments, final value)."""
    acked = 0
    a = store.read("c", token=1 if fence_reads else None).value or 0
    b = store.read("c", token=2 if fence_reads else None).value or 0
    for tok, v in ((1, a), (2, b)):
        try:
            store.write("c", v + 1, token=tok)
            acked += 1
        except StaleTokenError:
            pass
    return acked, store.read("c").value


def test_write_only_fencing_loses_an_update_in_rmw():
    acked, final = _rmw_interleaving(FencedStore(), fence_reads=False)
    assert (acked, final) == (2, 1)  # two acknowledged increments, counter is 1


def test_fenced_reads_prevent_the_lost_update():
    acked, final = _rmw_interleaving(FencedStore(), fence_reads=True)
    assert (acked, final) == (1, 1)


def test_expected_version_compare_and_set(store):
    store.write("k", "a")
    store.write("k", "b", expected_version=1)
    with pytest.raises(ValueError):
        store.write("k", "c", expected_version=1)
    assert store.read("k").value == "b"


def test_audit_log_records_rejections(store):
    store.write("k", 1, token=2, writer="b")
    with pytest.raises(StaleTokenError):
        store.write("k", 0, token=1, writer="a")
    log = store.audit_log("k")
    assert [(r["op"], r["writer"], r["accepted"]) for r in log] == [("write", "b", 1), ("write", "a", 0)]
    assert "max_token=2" in log[1]["detail"]


def test_rejected_write_leaves_value_and_version_untouched(store):
    store.write("k", 1, token=3)
    with pytest.raises(StaleTokenError):
        store.write("k", 99, token=2)
    r = store.read("k")
    assert (r.value, r.version) == (1, 1)
