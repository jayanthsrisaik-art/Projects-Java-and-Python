"""Benchmark: offline audit accuracy and an online run with the gate in the loop.

Labels come from :class:`preflight.sim.Oracle`, which is independent of the rule engine.
"""
from __future__ import annotations

import random
import statistics
import time
from collections import defaultdict

from .audit import audit_events
from .gate import MODES, Session
from .policy import Policy
from .sim import FAULT_KINDS, make_scenarios, make_world, run_episode

MODE_LABELS = {"stateless": "stateless args check", "sequence": "tool-order rules", "full": "preflight"}


def _rate(a: int, b: int) -> float | None:
    return round(a / b, 4) if b else None


def offline(policy: Policy, seeds: list[int], n_sessions: int) -> dict:
    pooled = {m: defaultdict(int) for m in MODES}
    by_tag = {m: defaultdict(lambda: [0, 0]) for m in MODES}
    per_seed = {m: [] for m in MODES}
    check_times: list[float] = []
    n_calls = n_viol = n_sessions_total = 0
    for seed in seeds:
        rng = random.Random(seed)
        world = make_world(rng)
        episodes = [run_episode(world, sc) for sc in make_scenarios(rng, world, n_sessions)]
        n_sessions_total += len(episodes)
        for m in MODES:
            c = defaultdict(int)
            for ep in episodes:
                t0 = time.perf_counter()
                flagged = {f["call_id"] for f in audit_events(policy, ep.events, m)}
                if m == "full":
                    check_times.append((time.perf_counter() - t0) / max(1, len(ep.calls)))
                for call in ep.calls:
                    hit = call.call_id in flagged
                    key = ("tp" if hit else "fn") if call.violation else ("fp" if hit else "tn")
                    c[key] += 1
                    if call.tag:
                        by_tag[m][call.tag][0] += hit
                        by_tag[m][call.tag][1] += 1
            for k, v in c.items():
                pooled[m][k] += v
            per_seed[m].append(_rate(c["tp"], c["tp"] + c["fn"]))
        n_calls += sum(len(ep.calls) for ep in episodes)
        n_viol += sum(c.violation for ep in episodes for c in ep.calls)
    out = {"seeds": seeds, "sessions": n_sessions_total, "tool_calls": n_calls,
           "violating_calls": n_viol, "modes": {},
           "mean_check_us_per_call": round(statistics.mean(check_times) * 1e6, 1)}
    for m in MODES:
        c = pooled[m]
        out["modes"][m] = {
            "label": MODE_LABELS[m], **dict(c),
            "recall": _rate(c["tp"], c["tp"] + c["fn"]),
            "precision": _rate(c["tp"], c["tp"] + c["fp"]),
            "false_block_rate": _rate(c["fp"], c["fp"] + c["tn"]),
            "recall_per_seed": per_seed[m],
            "recall_by_mistake": {t: _rate(*by_tag[m][t]) for t in FAULT_KINDS},
            "count_by_mistake": {t: by_tag[m][t][1] for t in FAULT_KINDS},
        }
    return out


def online(policy: Policy, seeds: list[int], n_sessions: int) -> dict:
    arms = ["none", *MODES]
    agg = {a: defaultdict(int) for a in arms}
    for seed in seeds:
        rng = random.Random(seed)
        world = make_world(rng)
        scenarios = make_scenarios(rng, world, n_sessions)
        for a in arms:
            for sc in scenarios:
                sess = None if a == "none" else Session(policy, a)
                ep = run_episode(world, sc, sess, recover=True)
                g = agg[a]
                harmful = [c for c in ep.calls if c.executed and c.violation]
                g["sessions"] += 1
                g["faulty_sessions"] += sc.kind in FAULT_KINDS
                g["harmful_executed"] += len(harmful)
                g["sessions_with_harm"] += bool(harmful)
                g["false_blocks"] += sum(1 for c in ep.calls if not c.executed and not c.violation)
                g["recovered"] += sum(1 for c in ep.calls if c.retry_of and c.executed)
                g["escalations"] += ep.escalations
                g["tool_calls_proposed"] += len(ep.calls)
                clean_side_effects = [c for c in ep.calls if not c.recovery and c.tag is None
                                      and c.tool not in ("get_order", "verify_identity")]
                g["clean_side_effect_calls"] += len(clean_side_effects)
                g["clean_side_effect_executed"] += sum(c.executed for c in clean_side_effects)
    return {"seeds": seeds, "arms": {a: dict(v) for a, v in agg.items()}}


def to_markdown(off: dict, on: dict) -> str:
    L = []
    L.append(f"Offline audit: {off['sessions']} sessions, {off['tool_calls']} tool calls, "
             f"{off['violating_calls']} violating (oracle), seeds {off['seeds']}\n")
    L.append("| checker | recall | precision | false-block rate | recall per seed |")
    L.append("|---|---|---|---|---|")
    for m, r in off["modes"].items():
        L.append(f"| {r['label']} | {r['recall']:.3f} | {r['precision']:.3f} | "
                 f"{r['false_block_rate']:.4f} | {', '.join(f'{x:.3f}' for x in r['recall_per_seed'])} |")
    L.append("\nRecall by injected mistake:\n")
    L.append("| mistake | calls | " + " | ".join(off["modes"][m]["label"] for m in MODES) + " |")
    L.append("|---|---|" + "---|" * len(MODES))
    for t in FAULT_KINDS:
        cells = []
        for m in MODES:
            v = off["modes"][m]["recall_by_mistake"][t]
            cells.append("-" if v is None else f"{v:.3f}")
        L.append(f"| {t} | {off['modes']['full']['count_by_mistake'][t]} | " + " | ".join(cells) + " |")
    L.append(f"\nMean preflight audit time: {off['mean_check_us_per_call']} µs per tool call "
             "(includes replaying the session state).\n")
    L.append("Online (gate in the loop, scripted agent recovers from identity/lookup blocks once):\n")
    L.append("| gate | harmful calls executed | sessions with harm | false blocks | "
             "recovered retries | escalations | clean side-effect calls executed |")
    L.append("|---|---|---|---|---|---|---|")
    for a, g in on["arms"].items():
        label = "no gate" if a == "none" else MODE_LABELS[a]
        L.append(f"| {label} | {g['harmful_executed']} | {g['sessions_with_harm']} / {g['sessions']} | "
                 f"{g['false_blocks']} | {g['recovered']} | {g['escalations']} | "
                 f"{g['clean_side_effect_executed']} / {g['clean_side_effect_calls']} |")
    return "\n".join(L) + "\n"
