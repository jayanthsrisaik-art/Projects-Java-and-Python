"""Real-time check with OS threads, real sleeps and SQLite files.

One "slow" thread sleeps longer than the lease TTL between its read and its
write (a stand-in for a GC pause). The other threads keep incrementing. The
same workload runs once per strategy, on fresh database files.
"""

from __future__ import annotations

import os
import tempfile
import threading
import time

from .locks import Lease, LockService
from .store import FencedStore, StaleTokenError

LOCK = "live-lock"
KEY = "counter"


def run_live(strategy: str, workers: int = 4, seconds: float = 1.5, ttl: float = 0.15,
             pause: float = 0.4, slow_every: int = 3) -> dict:
    if strategy not in {"lease", "fence-rw"}:
        raise ValueError("live mode supports 'lease' and 'fence-rw'")
    fence = strategy == "fence-rw"
    with tempfile.TemporaryDirectory() as tmp:
        locks = LockService(os.path.join(tmp, "locks.db"))
        store = FencedStore(os.path.join(tmp, "store.db"))
        acked = [0] * workers
        rejected = [0] * workers
        stop_at = time.monotonic() + seconds

        def work(wid: int) -> None:
            owner = f"t{wid}"
            n = 0
            while time.monotonic() < stop_at:
                res = locks.acquire(LOCK, owner, ttl)
                if not isinstance(res, Lease):
                    time.sleep(min(res.retry_after, 0.01))
                    continue
                n += 1
                tok = res.token if fence else None
                try:
                    v = store.read(KEY, token=tok, reader=owner).value or 0
                    if wid == 0 and n % slow_every == 0:
                        time.sleep(pause)  # stalls past the lease TTL
                    else:
                        time.sleep(0.001)
                    store.write(KEY, v + 1, token=tok, writer=owner)
                    acked[wid] += 1
                except StaleTokenError:
                    rejected[wid] += 1
                finally:
                    locks.release(LOCK, owner, res.token)
                time.sleep(0.001)

        threads = [threading.Thread(target=work, args=(i,)) for i in range(workers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        final = store.read(KEY).value or 0
        locks.close()
        store.close()
    total = sum(acked)
    return {"strategy": strategy, "acked": total, "final_value": final,
            "lost_updates": total - final, "rejected": sum(rejected)}
