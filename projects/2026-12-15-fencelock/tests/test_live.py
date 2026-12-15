from fencelock.live import run_live


def test_live_fenced_run_loses_nothing():
    r = run_live("fence-rw", workers=3, seconds=0.8, ttl=0.1, pause=0.25, slow_every=2)
    assert r["acked"] > 0
    assert r["lost_updates"] == 0
    assert r["rejected"] >= 1  # the slow thread's stale write or read was refused
