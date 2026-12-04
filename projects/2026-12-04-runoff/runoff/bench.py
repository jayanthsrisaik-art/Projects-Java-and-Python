"""Measurements reported in the README.

    python -m runoff.bench            # full run (about a minute)
    python -m runoff.bench --quick    # smaller sizes, used by the test-suite

1. Count correctness: random messy elections counted by the production
   tabulator and the independent oracle; every round's tallies, exhaustion
   counts and eliminations must match.
2. Double voting under concurrency: every voter token is submitted by several
   threads at once, through Store.cast and through the check-then-insert
   baseline.
3. What IRV changes: synthetic spatial electorates, comparing the IRV winner
   with the first-choice plurality leader and the Condorcet winner.
"""

from __future__ import annotations

import argparse
import random
import tempfile
import threading
from pathlib import Path

from .naive import naive_cast
from .oracle import oracle_count
from .store import Conflict, Store
from .tabulate import Rules, tabulate


def random_ballot(rng: random.Random, cands: list[str]) -> list[tuple[str, ...]]:
    marks = []
    for _ in range(rng.randint(0, len(cands) + 2)):
        r = rng.random()
        if r < 0.12:
            marks.append(())
        elif r < 0.18:
            marks.append(tuple(rng.sample(cands, min(2, len(cands)))))
        else:
            marks.append((rng.choice(cands),))
    return marks


def check_counts(n: int, seed: int = 1) -> dict:
    rng = random.Random(seed)
    mismatches = 0
    rounds = 0
    tiebreaks = {"previous_round": 0, "lot": 0}
    for i in range(n):
        cands = [f"C{j}" for j in range(rng.randint(1, 7))]
        # few ballots and few candidates make ties common
        ballots = [random_ballot(rng, cands) for _ in range(rng.randint(0, 40))]
        max_skips = rng.choice([0, 1, 2, None])
        lot_seed = f"s{i}"
        res = tabulate(ballots, cands, Rules(max_skips=max_skips, tiebreak_seed=lot_seed))
        win, orounds = oracle_count(ballots, cands, max_skips=max_skips, seed=lot_seed)
        same = win == res.winner and len(orounds) == len(res.rounds)
        if same:
            for r, (t, ex, el) in zip(res.rounds, orounds):
                if r.tallies != t or r.exhausted != ex or r.eliminated != el:
                    same = False
                    break
        mismatches += not same
        rounds += len(res.rounds)
        for r in res.rounds:
            if r.tiebreak:
                tiebreaks[r.tiebreak["method"]] += 1
    return {"elections": n, "rounds": rounds, "mismatches": mismatches,
            "tiebreaks": tiebreaks}


def race(tokens: int, per_token: int, mode: str, gap: float) -> dict:
    with tempfile.TemporaryDirectory() as d:
        store = Store(str(Path(d) / "race.db"))
        e = store.create("race", ["A", "B", "C"], tokens)
        eid = e["id"]
        accepted = 0
        lock = threading.Lock()
        rankings = [["A", "B"], ["B", "C"], ["C"], ["A"]]

        def submit(tok: str, k: int) -> None:
            nonlocal accepted
            ranking = rankings[k % len(rankings)]  # different ballots per attempt
            if mode == "naive":
                ok = naive_cast(store, eid, tok, ranking, gap=gap)
            else:
                try:
                    ok = not store.cast(eid, tok, ranking).replayed
                except Conflict:
                    ok = False
            if ok:
                with lock:
                    accepted += 1

        threads = [threading.Thread(target=submit, args=(t, k))
                   for t in e["tokens"] for k in range(per_token)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        conn = store._connect()
        stored = conn.execute("SELECT COUNT(*) FROM ballots").fetchone()[0]
        conn.close()
    return {"mode": mode, "tokens": tokens, "requests": tokens * per_token,
            "accepted": accepted, "ballots_stored": stored,
            "extra_ballots": stored - tokens}


def spatial(elections: int, voters: int, n_cands: int, max_rank: int, seed: int) -> dict:
    rng = random.Random(seed)
    stats = {"elections": elections, "irv_ne_plurality": 0, "condorcet_exists": 0,
             "irv_ne_condorcet": 0, "plurality_ne_condorcet": 0, "exhausted_final_share": 0.0}
    for _ in range(elections):
        cands = {f"K{j}": (rng.gauss(0, 1), rng.gauss(0, 1)) for j in range(n_cands)}
        names = list(cands)
        ballots = []
        for _ in range(voters):
            vx, vy = rng.gauss(0, 1), rng.gauss(0, 1)
            order = sorted(names, key=lambda c: (cands[c][0] - vx) ** 2 + (cands[c][1] - vy) ** 2)
            ballots.append([(c,) for c in order[:max_rank]])
        res = tabulate(ballots, names, Rules(max_skips=None))
        stats["irv_ne_plurality"] += res.winner != res.plurality_winner
        if res.condorcet_winner:
            stats["condorcet_exists"] += 1
            stats["irv_ne_condorcet"] += res.winner != res.condorcet_winner
            stats["plurality_ne_condorcet"] += res.plurality_winner != res.condorcet_winner
        last = res.rounds[-1]
        stats["exhausted_final_share"] += sum(last.exhausted.values()) / voters
    stats["exhausted_final_share"] = round(stats["exhausted_final_share"] / elections, 4)
    return stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args(argv)
    q = args.quick

    c = check_counts(300 if q else 5000)
    print(f"[1] oracle cross-check: {c['elections']} random elections, {c['rounds']} rounds, "
          f"mismatches={c['mismatches']}, tie-breaks previous_round={c['tiebreaks']['previous_round']} "
          f"lot={c['tiebreaks']['lot']}")

    tokens, per = (20, 3) if q else (60, 4)
    for mode in ("store", "naive"):
        r = race(tokens, per, mode, gap=0.005)
        print(f"[2] {mode:5s}: {r['requests']} concurrent requests for {r['tokens']} tokens -> "
              f"accepted {r['accepted']}, ballots stored {r['ballots_stored']}, "
              f"extra ballots {r['extra_ballots']}")

    for max_rank in (5, 2):
        s = spatial(60 if q else 1000, 301, 5, max_rank, seed=3)
        print(f"[3] spatial 2-D, 5 candidates, 301 voters, rank up to {max_rank}: "
              f"{s['elections']} elections; IRV != plurality in {s['irv_ne_plurality']}; "
              f"Condorcet winner exists in {s['condorcet_exists']}; IRV misses it in "
              f"{s['irv_ne_condorcet']}, plurality misses it in {s['plurality_ne_condorcet']}; "
              f"mean exhausted share in final round {s['exhausted_final_share']:.1%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
