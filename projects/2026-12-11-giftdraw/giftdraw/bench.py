"""Measured comparison of draw methods. Deterministic for a given --seed.

    python -m giftdraw.bench            # prints a Markdown report
    python -m giftdraw.bench --quick    # smaller sample sizes (used by tests)
"""

from __future__ import annotations

import argparse
import collections
import itertools
import random
import statistics
import time

from . import core
from .core import Problem, build_problem

UNIFORMITY_CASES = [
    ("4 people, no rules", list("ABCD"), None, []),
    ("6 people, 2 couples", list("ABCDEF"), ["x", "x", "y", "y", None, None], []),
    ("7 people, household of 3 + 1 rule", list("ABCDEFG"), ["h", "h", "h", None, None, None, None], [("D", "E")]),
]


def _tv(counts: collections.Counter, valid: list, n: int) -> tuple[float, float]:
    p = 1 / len(valid)
    tv = 0.5 * sum(abs(counts[v] / n - p) for v in valid)
    lo, hi = min(counts[v] for v in valid), max(counts[v] for v in valid)
    return tv, (hi / lo if lo else float("inf"))


def uniformity(samples: int, seed: int) -> list[str]:
    rows = ["| instance | valid draws | method | TV distance to uniform | most / least frequent draw |",
            "|---|---:|---|---:|---:|"]
    for label, names, hh, ex in UNIFORMITY_CASES:
        p = build_problem(names, hh, ex)
        valid = [q for q in itertools.permutations(range(p.n)) if p.is_valid(q)]
        methods = {
            "reference: uniform pick from enumerated list": lambda r: valid[r.randrange(len(valid))],
            "names in a hat, restart on dead end (baseline)": lambda r: tuple(core.hat_draw(p, r)[0]),
            "giftdraw rejection sampler": lambda r: tuple(core.sample(p, "any", r)[0]),
            "giftdraw exact sampler": lambda r: tuple(core.exact_any(p, r)),
        }
        for name, fn in methods.items():
            rng = random.Random(seed)
            counts = collections.Counter(fn(rng) for _ in range(samples))
            tv, ratio = _tv(counts, valid, samples)
            rows.append(f"| {label} | {len(valid)} | {name} | {tv:.3f} | {ratio:.2f} |")
    return rows


def hat_reliability(seed: int, trials: int) -> list[str]:
    """Feasible-but-tight instances: does the hat baseline give up, and how often must it restart?"""
    rng = random.Random(seed)
    rows = ["| restart budget | instances (all feasible) | hat draw gave up | mean hat attempts when it succeeded | giftdraw failures |",
            "|---:|---:|---:|---:|---:|"]
    instances = []
    while len(instances) < trials:
        n = 10
        forbidden = frozenset((g, r) for g in range(n) for r in range(n) if g != r and rng.random() < 0.6)
        p = Problem(tuple(f"P{i}" for i in range(n)), forbidden)
        if core.check(p)["feasible"]:
            instances.append(p)
    for budget in (10, 100, 1000):
        gave_up, attempts, ours_failed = 0, [], 0
        r = random.Random(seed + budget)
        for p in instances:
            a, used = core.hat_draw(p, r, max_restarts=budget)
            if a is None:
                gave_up += 1
            else:
                attempts.append(used)
            got, _ = core.sample(p, "any", r)
            ours_failed += not p.is_valid(got)
        mean = f"{statistics.mean(attempts):.1f}" if attempts else "-"
        rows.append(f"| {budget} | {len(instances)} | {gave_up} ({gave_up / len(instances):.1%}) | {mean} | {ours_failed} |")
    return rows


def _random_group(rng: random.Random, n: int) -> Problem:
    sizes = []
    while sum(sizes) < n:
        sizes.append(rng.choice([1, 1, 2, 2, 3, 4]))
    households = []
    for i, s in enumerate(sizes):
        households += [f"h{i}"] * s
    households = households[:n]
    names = [f"P{i}" for i in range(n)]
    exclusions = set()
    for _ in range(n // 4):
        a, b = rng.sample(names, 2)
        exclusions.add((a, b))
    return build_problem(names, households, sorted(exclusions))


def _drop(p: Problem, x: int) -> tuple[Problem, list[int]]:
    keep = [i for i in range(p.n) if i != x]
    pos = {old: new for new, old in enumerate(keep)}
    sub = Problem(tuple(p.names[i] for i in keep),
                  frozenset((pos[g], pos[r]) for g, r in p.forbidden if g != x and r != x))
    return sub, keep


def repairs(seed: int, trials: int) -> list[str]:
    rows = ["| mode | group size | event | giftdraw: givers whose recipient changed (mean / max) | full redraw (mean) | giftdraw method |",
            "|---|---|---|---:|---:|---|"]
    for mode in core.MODES:
        for lo, hi in ((8, 15), (30, 60)):
            rng = random.Random(seed + lo + (0 if mode == "any" else 1000))
            ours_w, redraw_w, methods_w = [], [], collections.Counter()
            ours_j, redraw_j, methods_j = [], [], collections.Counter()
            done = 0
            while done < trials:
                n = rng.randint(lo, hi)
                full = _random_group(rng, n)
                if not core.check(full, mode)["feasible"]:
                    continue
                x = rng.randrange(n)
                sub, keep = _drop(full, x)
                if not core.check(sub, mode)["feasible"]:
                    continue
                before, _ = core.sample(full, mode, rng)
                # withdrawal of x
                pos = {old: new for new, old in enumerate(keep)}
                old = [pos.get(before[g], -1) for g in keep]
                after, method = core.repair_withdrawal(sub, old, rng, mode)
                assert sub.is_valid(after, mode)
                ours_w.append(sum(1 for g in range(sub.n) if after[g] != old[g]))
                methods_w[method] += 1
                fresh, _ = core.sample(sub, mode, rng)
                redraw_w.append(sum(1 for g in range(sub.n) if fresh[g] != old[g]))
                # late join of x into the draw over the others
                base, _ = core.sample(sub, mode, rng)
                old_full = [-1] * n
                for g_sub, r_sub in enumerate(base):
                    old_full[keep[g_sub]] = keep[r_sub]
                joined, jmethod = core.insert_late_joiner(full, old_full, x, rng, mode)
                assert full.is_valid(joined, mode)
                ours_j.append(sum(1 for g in keep if joined[g] != old_full[g]))
                methods_j[jmethod] += 1
                fresh_full, _ = core.sample(full, mode, rng)
                redraw_j.append(sum(1 for g in keep if fresh_full[g] != old_full[g]))
                done += 1
            fmt = lambda c: ", ".join(f"{k} {v}" for k, v in sorted(c.items()))
            rows.append(f"| {mode} | {lo}-{hi} | someone withdraws | {statistics.mean(ours_w):.2f} / {max(ours_w)} | "
                        f"{statistics.mean(redraw_w):.2f} | {fmt(methods_w)} |")
            rows.append(f"| {mode} | {lo}-{hi} | someone joins late | {statistics.mean(ours_j):.2f} / {max(ours_j)} | "
                        f"{statistics.mean(redraw_j):.2f} | {fmt(methods_j)} |")
    return rows


def timing(seed: int, repeats: int) -> list[str]:
    rows = ["| participants | mode | method | median draw time (ms) |", "|---:|---|---|---:|"]
    rng = random.Random(seed)
    for n in (16, 200):
        p = _random_group(rng, n)
        for mode in core.MODES:
            times, methods = [], collections.Counter()
            for _ in range(repeats):
                t = time.perf_counter()
                a, method = core.sample(p, mode, rng)
                times.append((time.perf_counter() - t) * 1000)
                methods[method] += 1
                assert p.is_valid(a, mode)
            rows.append(f"| {n} | {mode} | {', '.join(sorted(methods))} | {statistics.median(times):.1f} |")
    return rows


def main(argv: list[str] | None = None) -> str:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=2026)
    ap.add_argument("--quick", action="store_true")
    args = ap.parse_args(argv)
    q = args.quick
    out = [
        "## Uniformity (any mode)",
        f"{2_000 if q else 40_000} draws per method; TV = total-variation distance between the observed "
        "frequencies and the uniform distribution over all valid draws. The reference row shows the noise "
        "floor of a perfectly uniform sampler at this sample size.",
        "",
        *uniformity(2_000 if q else 40_000, args.seed),
        "",
        "## Names-in-a-hat baseline on tight rules",
        "10 people, each pair forbidden with probability 0.6, only feasible instances kept.",
        "",
        *hat_reliability(args.seed, 20 if q else 300),
        "",
        "## Changes after the draw",
        "Mean number of *existing* givers whose recipient changes. Random groups with households of 1-4 and n/4 extra rules.",
        "",
        *repairs(args.seed, 5 if q else 200),
        "",
        "## Draw time",
        "",
        *timing(args.seed, 3 if q else 25),
    ]
    text = "\n".join(out)
    print(text)
    return text


if __name__ == "__main__":
    main()
