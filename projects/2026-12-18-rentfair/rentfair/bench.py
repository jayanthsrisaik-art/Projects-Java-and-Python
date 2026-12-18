"""Benchmark the maximin envy-free rule against common rent-splitting rules.

Synthetic households: each room has a shared quality (size, light, bathroom)
plus each housemate's idiosyncratic taste; a share of housemates are
"indifferent" and bid an equal split. Bids are scaled to the rent in whole
cents. Every rule uses the same welfare-maximising room assignment, so the
comparison is only about prices.

Rules compared
- equal: everyone pays rent / n
- mean-bid: each room costs the average of the housemates' bids for it
- ef-favour-first: an envy-free solution that maximises the first
  housemate's utility (what an arbitrary LP solver may return)
- maximin-allow-negative: the envy-free solution maximising the minimum
  utility, where a room may get a negative price
- maximin (rentfair default): the same with every price >= 0
"""
from __future__ import annotations

import math
import random
import time
from fractions import Fraction

from . import core


RULES = ("equal", "mean-bid", "ef-favour-first", "maximin-allow-negative", "maximin")


def synthetic_household(rng: random.Random, n: int) -> tuple[list[list[int]], int]:
    rent = rng.randrange(800, 1600) * n * 100  # cents
    quality = [rng.gauss(0, 1) for _ in range(n)]
    taste = rng.uniform(0.2, 0.8)
    bids = []
    for _ in range(n):
        if rng.random() < 0.15:
            w = [Fraction(1)] * n
        else:
            w = [Fraction(math.exp(0.35 * quality[j] + taste * rng.gauss(0, 1))).limit_denominator(10**6) for j in range(n)]
        bids.append(core.largest_remainder(w, rent))
    return bids, rent


def evaluate(households: int = 2000, seed: int = 0, sizes=(3, 4, 5, 6)) -> dict:
    rng = random.Random(seed)
    stats = {}
    timings = []
    for n in sizes:
        acc = {k: {"envy_households": 0, "max_envy_sum": 0, "worst_envy": 0, "min_util_sum": Fraction(0)}
               for k in RULES}
        for a in acc.values():
            a["negative_price_households"] = 0
        exact_ef_cents = 0
        for _ in range(households):
            V, R = synthetic_household(rng, n)
            t0 = time.perf_counter()
            sol = core.solve(V, R)
            timings.append(time.perf_counter() - t0)
            room_of = sol.room_of
            if sol.max_envy_cents == 0:
                exact_ef_cents += 1
            fav = core.ef_utilities(V, room_of, R, favour=0)
            fav_prices = core.round_prices(V, room_of, core.prices_from_utilities(V, room_of, fav), R)
            neg = core.solve(V, R, allow_negative=True)
            rules = {
                "equal": core.equal_split_prices(n, R),
                "mean-bid": core.mean_bid_prices(V, R),
                "ef-favour-first": fav_prices,
                "maximin-allow-negative": neg.prices_cents,
                "maximin": sol.prices_cents,
            }
            for name, prices in rules.items():
                e = core.max_envy(V, room_of, prices)
                a = acc[name]
                a["envy_households"] += e > 1
                a["max_envy_sum"] += e
                a["worst_envy"] = max(a["worst_envy"], e)
                a["negative_price_households"] += any(p < 0 for p in prices)
                a["min_util_sum"] += min(V[i][room_of[i]] - prices[room_of[i]] for i in range(n))
        stats[n] = {
            "households": households,
            "rules": {
                k: {
                    "share_with_envy_over_1c": a["envy_households"] / households,
                    "mean_max_envy_dollars": a["max_envy_sum"] / households / 100,
                    "worst_envy_dollars": a["worst_envy"] / 100,
                    "mean_min_utility_dollars": float(a["min_util_sum"]) / households / 100,
                    "negative_price_households": a["negative_price_households"],
                }
                for k, a in acc.items()
            },
            "maximin_zero_envy_in_cents": exact_ef_cents / households,
        }
    timings.sort()
    return {"seed": seed, "sizes": list(sizes), "by_size": stats,
            "solve_ms_median": 1000 * timings[len(timings) // 2], "solve_ms_p99": 1000 * timings[int(len(timings) * 0.99)]}


def to_markdown(rep: dict) -> str:
    lines = [f"# rentfair benchmark (seed {rep['seed']})", "",
             "Envy is measured in whole cents with the maximin rule's welfare-maximising assignment for every rule. "
             "'Min utility' is the worst-off housemate's surplus (value of their room minus its price).", ""]
    for n, s in rep["by_size"].items():
        lines += [f"## {n} housemates ({s['households']} households)", "",
                  "| rule | households with envy > 1¢ | mean max envy | worst envy | mean min utility | households with a negative price |",
                  "|---|---:|---:|---:|---:|---:|"]
        for k, r in s["rules"].items():
            lines.append(f"| {k} | {100 * r['share_with_envy_over_1c']:.1f}% | ${r['mean_max_envy_dollars']:.2f} | "
                         f"${r['worst_envy_dollars']:.2f} | ${r['mean_min_utility_dollars']:.2f} | {r['negative_price_households']} |")
        lines += ["", f"maximin: exactly envy-free after rounding to cents in {100 * s['maximin_zero_envy_in_cents']:.1f}% "
                  "of households.", ""]
    lines.append(f"Solve time per household: median {rep['solve_ms_median']:.2f} ms, p99 {rep['solve_ms_p99']:.2f} ms "
                 "(pure Python, includes rounding search).")
    return "\n".join(lines) + "\n"
