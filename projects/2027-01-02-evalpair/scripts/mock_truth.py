"""Print the mock backend's *true* expected pass rate per tag for each sample variant.

Only possible because the mock is a simulation: it lets the README check whether a compare
report's per-tag findings are real effects or noise.
"""

from __future__ import annotations

import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from evalpair.backends import MockBackend, load_variant  # noqa: E402
from evalpair.io import load_cases  # noqa: E402

root = Path(__file__).resolve().parents[1]
cases = load_cases(root / "samples" / "cases.jsonl")
be = MockBackend()
names = ["prompt_a", "prompt_b", "cheap_model"]
truth = {}
for n in names:
    v = load_variant(root / "samples" / "variants" / f"{n}.json")
    per = defaultdict(list)
    for c in cases:
        p = be.p_correct(v, c)
        per["(all)"].append(p)
        for t in c.tags:
            per[t].append(p)
    truth[n] = {t: sum(ps) / len(ps) for t, ps in per.items()}

print("| tag | prompt_a | prompt_b | B-A | cheap_model | cheap-A |")
print("|---|---|---|---|---|---|")
for t in sorted(truth["prompt_a"]):
    a, b, c = (truth[n][t] for n in names)
    print(f"| {t} | {a:.3f} | {b:.3f} | {100 * (b - a):+.1f} pp | {c:.3f} | {100 * (c - a):+.1f} pp |")
