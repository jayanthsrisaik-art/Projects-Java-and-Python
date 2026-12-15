import pytest

from conftest import FakeClock
from fencelock.locks import Denied, Lease, LockService


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def svc(clock):
    return LockService(clock=clock)


def test_first_grant_gets_token_1_and_expiry_from_service_clock(svc, clock):
    lease = svc.acquire("L", "a", 2.0)
    assert isinstance(lease, Lease)
    assert lease.token == 1
    assert lease.expires_at == clock.t + 2.0


def test_held_lock_is_denied_with_retry_after(svc, clock):
    svc.acquire("L", "a", 2.0)
    clock.advance(0.5)
    res = svc.acquire("L", "b", 2.0)
    assert isinstance(res, Denied)
    assert res.holder == "a"
    assert res.retry_after == pytest.approx(1.5)


def test_expired_lease_is_regranted_with_strictly_higher_token(svc, clock):
    tokens = []
    for i in range(5):
        tokens.append(svc.acquire("L", f"o{i}", 1.0).token)
        clock.advance(1.0)  # expiry is exclusive: at expires_at the lease is gone
    assert tokens == [1, 2, 3, 4, 5]


def test_tokens_increase_after_release_too(svc):
    a = svc.acquire("L", "a", 1.0)
    assert svc.release("L", "a", a.token)
    b = svc.acquire("L", "b", 1.0)
    assert b.token == a.token + 1


def test_locks_are_independent(svc):
    assert svc.acquire("x", "a", 1.0).token == 1
    assert svc.acquire("y", "a", 1.0).token == 1


def test_same_owner_reacquire_is_idempotent_and_extends(svc, clock):
    a1 = svc.acquire("L", "a", 1.0)
    clock.advance(0.6)
    a2 = svc.acquire("L", "a", 1.0)
    assert a2.token == a1.token
    assert a2.expires_at == pytest.approx(clock.t + 1.0)


def test_renew_requires_current_unexpired_lease(svc, clock):
    a = svc.acquire("L", "a", 1.0)
    clock.advance(0.5)
    r = svc.renew("L", "a", a.token, 1.0)
    assert r is not None and r.expires_at == pytest.approx(clock.t + 1.0)
    assert svc.renew("L", "b", a.token, 1.0) is None  # wrong owner
    assert svc.renew("L", "a", a.token + 1, 1.0) is None  # wrong token
    clock.advance(1.0)
    assert svc.renew("L", "a", a.token, 1.0) is None  # expired


def test_stale_holder_cannot_release_new_holders_lock(svc, clock):
    a = svc.acquire("L", "a", 1.0)
    clock.advance(1.5)
    b = svc.acquire("L", "b", 1.0)
    assert not svc.release("L", "a", a.token)
    st = svc.status("L")
    assert st.held and st.owner == "b" and st.token == b.token


def test_status_of_unknown_and_expired(svc, clock):
    assert svc.status("nope").held is False
    svc.acquire("L", "a", 1.0)
    clock.advance(2.0)
    st = svc.status("L")
    assert st.held is False and st.owner is None and st.token == 1


@pytest.mark.parametrize("name,owner,ttl", [("", "a", 1.0), ("L", "", 1.0), ("L", "a", 0), ("L", "a", -1)])
def test_input_validation(svc, name, owner, ttl):
    with pytest.raises(ValueError):
        svc.acquire(name, owner, ttl)


def test_tokens_survive_restart_and_held_leases_are_rearmed(tmp_path):
    path = str(tmp_path / "locks.db")
    c1 = FakeClock(1000.0)
    s1 = LockService(path, clock=c1)
    a = s1.acquire("L", "a", 5.0)
    s1.close()
    # new process: monotonic clock restarted near zero
    c2 = FakeClock(3.0)
    s2 = LockService(path, clock=c2)
    res = s2.acquire("L", "b", 5.0)
    assert isinstance(res, Denied) and res.retry_after == pytest.approx(5.0)
    c2.advance(5.0)
    b = s2.acquire("L", "b", 5.0)
    assert b.token == a.token + 1


def test_without_rearm_a_clock_reset_would_hand_out_the_lock_early(tmp_path):
    path = str(tmp_path / "locks.db")
    s1 = LockService(path, clock=FakeClock(1000.0))
    s1.acquire("L", "a", 5.0)
    s1.close()
    # old expiry (1005) is far in the future of the new clock: lock looks held for ~1000 s.
    s2 = LockService(path, clock=FakeClock(3.0), assume_clock_reset=False)
    res = s2.acquire("L", "b", 5.0)
    assert isinstance(res, Denied) and res.retry_after == pytest.approx(1002.0)


def test_concurrent_acquire_grants_exactly_one(tmp_path):
    import threading

    svc = LockService(str(tmp_path / "l.db"))
    results = []
    barrier = threading.Barrier(16)

    def go(i):
        barrier.wait()
        results.append(svc.acquire("L", f"o{i}", 30.0))

    ts = [threading.Thread(target=go, args=(i,)) for i in range(16)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sum(isinstance(r, Lease) for r in results) == 1
