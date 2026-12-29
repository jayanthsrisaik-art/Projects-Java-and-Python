"""Long-running soundness fuzz (the unit test runs a short version).

    python scripts/stress_fuzz.py --seconds 100 --seed 7

Counts (pattern, document) pairs where ``re`` matches but the trigram plan
would have filtered the document out.  The expected count is 0.  Patterns for
which ``re`` itself takes more than 0.2 s (catastrophic backtracking) are
skipped and counted.  POSIX only (uses SIGALRM).
"""

import argparse
import random
import re
import signal
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from test_fuzz import rand_doc, rand_pattern  # noqa: E402
from trigrep.index import doc_trigrams  # noqa: E402
from trigrep.plan import plan  # noqa: E402


class _Timeout(Exception):
    pass


def _alarm(*_):
    raise _Timeout()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    signal.signal(signal.SIGALRM, _alarm)
    rng = random.Random(a.seed)
    docs = [rand_doc(rng) for _ in range(80)] + ["".join(rng.choice("abAB") for _ in range(18)) for _ in range(20)]
    tris = [doc_trigrams(d) for d in docs]
    patterns = pairs = matches = rejected = unsound = skipped = 0
    t0 = time.time()
    while time.time() - t0 < a.seconds:
        patterns += 1
        p = rand_pattern(rng)
        if rng.random() < 0.2:
            p = "[ab]" * rng.randint(4, 7) + p  # large exact sets: exercises set trimming
        icase = rng.random() < 0.3
        q = plan(p, icase).query
        rx = re.compile(p, re.M | (re.I if icase else 0))
        signal.setitimer(signal.ITIMER_REAL, 0.2)
        try:
            res = [(bool(rx.search(d)), q.eval(t.__contains__)) for d, t in zip(docs, tris)]
        except _Timeout:
            skipped += 1
            continue
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
        for (hit, accepted), d in zip(res, docs):
            pairs += 1
            if hit:
                matches += 1
                if not accepted:
                    unsound += 1
                    print("UNSOUND", repr(p), icase, repr(d), q)
            elif not accepted:
                rejected += 1
    print(f"patterns={patterns} pairs={pairs} re_matches={matches} filtered_out={rejected} "
          f"unsound={unsound} skipped_slow_re={skipped}")
    return 1 if unsound else 0


if __name__ == "__main__":
    sys.exit(main())
