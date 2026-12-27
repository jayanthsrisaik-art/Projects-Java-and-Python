"""Event-level evaluation against simulator ground truth, threshold tuning on a
validation fleet, and the held-out benchmark."""
from __future__ import annotations

import csv
import datetime as dt
import json
import os
import statistics
import time
from collections import Counter, defaultdict
from dataclasses import asdict

from . import detect, model, sim, store

MATERIAL_LOSS = 0.08   # an event counts once the true daily loss reaches 8%
RECOVERY_DAYS = 7      # days after a fault ends that are neither healthy nor faulty
FALSE_BUDGET = 0.25    # max false episodes ("truck rolls") per site-year when tuning
GRID_THR = [round(0.70 + 0.01 * i, 2) for i in range(28)]
GRID_K = [1, 2, 3, 4]
MATCHED_BUDGETS = (0.05, 0.1, 0.2, 0.4)


def load_truth(path: str) -> dict:
    by_site: dict[str, list] = defaultdict(list)
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            by_site[r["site_id"]].append((r["date"], r["cause"], float(r["loss"])))
    return by_site


def truth_events(truth: dict, start_date: str):
    """Return (events, healthy_days, ignore_days).

    An event is a contiguous run of one cause. It is *material* if its loss
    ever reaches MATERIAL_LOSS; immaterial runs and recovery tails are ignored
    (neither a miss nor a false alert)."""
    events, healthy, ignore = [], set(), set()
    for sid, rows in truth.items():
        rows = [r for r in rows if r[0] >= start_date]
        i = 0
        while i < len(rows):
            d, cause, _ = rows[i]
            if not cause:
                i += 1
                continue
            j = i
            while j + 1 < len(rows) and rows[j + 1][1] == cause:
                j += 1
            run = rows[i:j + 1]
            material = [r[0] for r in run if r[2] >= MATERIAL_LOSS]
            end = dt.date.fromisoformat(run[-1][0])
            tail = {(sid, (end + dt.timedelta(days=x)).isoformat()) for x in range(1, RECOVERY_DAYS + 1)}
            if material:
                events.append({"site_id": sid, "cause": cause, "start": run[0][0], "first_material": material[0],
                               "end": run[-1][0], "peak_loss": max(r[2] for r in run)})
            else:
                ignore.update((sid, r[0]) for r in run)
            ignore.update(tail)
            i = j + 1
        for d, cause, _ in rows:
            if not cause:
                healthy.add((sid, d))
    healthy -= ignore
    return events, healthy, ignore


def score_episodes(episodes, events, healthy) -> dict:
    alerted = defaultdict(set)
    for ep in episodes:
        alerted[ep.site_id].update(ep.days)
    false_days = sum(1 for sid, days in alerted.items() for d in days if (sid, d) in healthy)
    per_cause = defaultdict(lambda: [0, 0])
    delays, cause_hits, confusion = [], 0, Counter()
    for ev in events:
        lo = ev["start"]
        hi = (dt.date.fromisoformat(ev["end"]) + dt.timedelta(days=3)).isoformat()
        hits = sorted((ep for ep in episodes if ep.site_id == ev["site_id"]
                       and any(lo <= d <= hi for d in ep.days)), key=lambda e: e.opened_on)
        per_cause[ev["cause"]][1] += 1
        if not hits:
            continue
        per_cause[ev["cause"]][0] += 1
        first = hits[0]
        delay = (dt.date.fromisoformat(max(first.opened_on, ev["first_material"]))
                 - dt.date.fromisoformat(ev["first_material"])).days
        delays.append(delay)
        if first.cause is not None:
            confusion[(ev["cause"], first.cause)] += 1
            cause_hits += first.cause == ev["cause"]
    false_eps = 0
    for ep in episodes:
        overlaps = False
        for ev in events:
            if ev["site_id"] != ep.site_id:
                continue
            hi = (dt.date.fromisoformat(ev["end"]) + dt.timedelta(days=RECOVERY_DAYS)).isoformat()
            if any(ev["start"] <= d <= hi for d in ep.days):
                overlaps = True
                break
        if not overlaps and any((ep.site_id, d) in healthy for d in ep.days):
            false_eps += 1
    detected = sum(v[0] for v in per_cause.values())
    n_site_years = len(healthy) / 365.0
    out = {
        "events": len(events),
        "detected": detected,
        "recall": round(detected / len(events), 3) if events else None,
        "per_cause_recall": {c: f"{v[0]}/{v[1]}" for c, v in sorted(per_cause.items())},
        "median_delay_days": statistics.median(delays) if delays else None,
        "mean_delay_days": round(statistics.mean(delays), 2) if delays else None,
        "false_alert_days_per_100": round(100.0 * false_days / max(len(healthy), 1), 3),
        "false_episodes": false_eps,
        "false_episodes_per_site_year": round(false_eps / max(n_site_years, 1e-9), 3),
        "healthy_site_days": len(healthy),
    }
    if confusion:
        n = sum(confusion.values())
        out["cause_accuracy"] = round(cause_hits / n, 3)
        out["cause_confusion"] = {f"{t}->{p}": c for (t, p), c in sorted(confusion.items())}
    return out


def build_fleet(work_dir: str, cfg: sim.FleetConfig):
    sim.generate(work_dir, cfg)
    db = os.path.join(work_dir, "pv.db")
    if os.path.exists(db):
        os.remove(db)
    conn = store.connect(db)
    store.ingest_sites(conn, os.path.join(work_dir, "sites.csv"))
    store.ingest_weather(conn, os.path.join(work_dir, "weather.csv"))
    store.ingest_telemetry(conn, os.path.join(work_dir, "telemetry.csv"))
    te = sim.train_end_date(cfg)
    model.compute_expected(conn, te, seed=cfg.seed)
    model.compute_daily(conn, te)
    truth = load_truth(os.path.join(work_dir, "truth.csv"))
    return conn, te, truth


def tune(conn, method: str, te: str, events, healthy) -> tuple[detect.Params, dict]:
    best = None
    for k in GRID_K:
        for thr in GRID_THR:
            p = detect.Params(thr=thr, k=k)
            eps = detect.run_alerts(conn, method, p, te, diagnose_causes=False)
            m = score_episodes(eps, events, healthy)
            if m["false_episodes_per_site_year"] > FALSE_BUDGET:
                continue
            key = (m["recall"], -m["false_episodes"], -(m["mean_delay_days"] or 99), -m["false_alert_days_per_100"])
            if best is None or key > best[0]:
                best = (key, p, m)
    if best is None:  # nothing within budget: fall back to the strictest setting
        p = detect.Params(thr=GRID_THR[0], k=GRID_K[-1])
        return p, score_episodes(detect.run_alerts(conn, method, p, te, False), events, healthy)
    return best[1], best[2]


ZERO_ONLY = detect.Params(thr=0.0, k=1, outage_thr=0.2)  # "is it producing at all?"


def benchmark(work_root: str, val_seed: int = 101, test_seeds=(202, 303, 404), n_sites: int = 40) -> dict:
    t0 = time.time()
    os.makedirs(work_root, exist_ok=True)
    cfg = sim.FleetConfig(seed=val_seed, n_sites=n_sites)
    conn, te, truth = build_fleet(os.path.join(work_root, f"fleet_{val_seed}"), cfg)
    events, healthy, _ = truth_events(truth, te)
    tuned, val_metrics = {}, {}
    for m in model.METHODS:
        tuned[m], val_metrics[m] = tune(conn, m, te, events, healthy)
    conn.close()

    rows = ["zero_only"] + list(model.METHODS)
    curve_eps: dict = {(m, thr, k): [] for m in model.METHODS for thr in GRID_THR for k in GRID_K}
    test: dict = {r: [] for r in rows}
    pooled_eps: dict = {r: [] for r in rows}
    pooled_events, pooled_healthy = [], set()
    for seed in test_seeds:
        cfg = sim.FleetConfig(seed=seed, n_sites=n_sites)
        conn, te, truth = build_fleet(os.path.join(work_root, f"fleet_{seed}"), cfg)
        events, healthy, _ = truth_events(truth, te)
        tag = f"s{seed}:"
        pooled_events += [dict(e, site_id=tag + e["site_id"]) for e in events]
        pooled_healthy |= {(tag + s, d) for s, d in healthy}
        for r in rows:
            method = "prior" if r == "zero_only" else r
            params = ZERO_ONLY if r == "zero_only" else tuned[r]
            eps = detect.run_alerts(conn, method, params, te, diagnose_causes=(r == "ml"))
            test[r].append({"seed": seed, **score_episodes(eps, events, healthy)})
            for ep in eps:
                ep.site_id = tag + ep.site_id
            pooled_eps[r] += eps
        for m, thr, k in curve_eps:
            eps = detect.run_alerts(conn, m, detect.Params(thr=thr, k=k), te, diagnose_causes=False)
            for ep in eps:
                ep.site_id = tag + ep.site_id
            curve_eps[(m, thr, k)] += eps
        conn.close()
    pooled = {r: score_episodes(pooled_eps[r], pooled_events, pooled_healthy) for r in rows}
    # Diagnostic only (thresholds above were fixed on validation): the best
    # recall each method could reach on the test fleets at a matched
    # false-episode budget, i.e. a comparison independent of threshold luck.
    curve = {key: score_episodes(eps, pooled_events, pooled_healthy) for key, eps in curve_eps.items()}
    matched = {}
    for b in MATCHED_BUDGETS:
        matched[str(b)] = {}
        for m in model.METHODS:
            ok = [(v["recall"], -v["false_episodes"], key) for key, v in curve.items()
                  if key[0] == m and v["false_episodes_per_site_year"] <= b]
            if ok:
                r, _, key = max(ok)
                matched[str(b)][m] = {"recall": r, "thr": key[1], "k": key[2],
                                      "false_episodes_per_site_year": curve[key]["false_episodes_per_site_year"]}
            else:
                matched[str(b)][m] = None
    return {
        "setup": {"validation_seed": val_seed, "test_seeds": list(test_seeds), "sites_per_fleet": n_sites,
                  "days": 365, "commissioning_days": sim.FleetConfig().train_days,
                  "material_loss": MATERIAL_LOSS, "false_episode_budget_per_healthy_site_year": FALSE_BUDGET},
        "tuned_params": {m: asdict(p) for m, p in tuned.items()},
        "validation": val_metrics,
        "test_pooled": pooled,
        "test_per_fleet": test,
        "test_matched_budget_diagnostic": matched,
        "runtime_s": round(time.time() - t0, 1),
    }


def to_markdown(res: dict) -> str:
    lines = ["# pvwatch benchmark (measured)", "",
             f"Validation fleet seed {res['setup']['validation_seed']} (thresholds tuned there), "
             f"held-out test fleets {res['setup']['test_seeds']}, {res['setup']['sites_per_fleet']} sites x "
             f"{res['setup']['days']} days each, first {res['setup']['commissioning_days']} days fault-free commissioning.",
             "", "## Held-out test fleets (pooled)", "",
             "| method | params | events | recall | median delay (d) | false alert days /100 healthy | false episodes | per healthy site-year | cause acc. |",
             "|---|---|---|---|---|---|---|---|---|"]
    for r, m in res["test_pooled"].items():
        p = res["tuned_params"].get(r)
        ptxt = f"thr={p['thr']}, k={p['k']}" if p else "score<0.2"
        lines.append(f"| {r} | {ptxt} | {m['events']} | {m['detected']} ({m['recall']:.1%}) | {m['median_delay_days']} | "
                     f"{m['false_alert_days_per_100']} | {m['false_episodes']} | {m['false_episodes_per_site_year']} | {m.get('cause_accuracy', '-')} |")
    lines += ["", "## Recall by cause (pooled)", "", "| method | " + " | ".join(sim.CAUSES) + " |",
              "|---|" + "---|" * len(sim.CAUSES)]
    for r, m in res["test_pooled"].items():
        lines.append(f"| {r} | " + " | ".join(m["per_cause_recall"].get(c, "-") for c in sim.CAUSES) + " |")
    lines += ["", "## Per test fleet", "", "| method | seed | recall | false alert days /100 | false episodes |",
              "|---|---|---|---|---|"]
    for r, ms in res["test_per_fleet"].items():
        for m in ms:
            lines.append(f"| {r} | {m['seed']} | {m['recall']:.1%} | {m['false_alert_days_per_100']} | {m['false_episodes']} |")
    lines += ["", "## Diagnostic: best test recall at a matched false-episode budget",
              "", "Not used for any choice above; shows each expected-energy model's quality independent of where "
              "its validation-tuned threshold happened to land.", "",
              "| false episodes per healthy site-year <= | " + " | ".join(model.METHODS) + " |",
              "|---|" + "---|" * len(model.METHODS)]
    for b, row in res["test_matched_budget_diagnostic"].items():
        cells = []
        for m in model.METHODS:
            v = row[m]
            cells.append("-" if v is None else f"{v['recall']:.1%} (thr={v['thr']}, k={v['k']})")
        lines.append(f"| {b} | " + " | ".join(cells) + " |")
    ml = res["test_pooled"]["ml"]
    if "cause_confusion" in ml:
        lines += ["", "## ml cause diagnosis (true -> predicted, detected events)", ""]
        lines += [f"- {k}: {v}" for k, v in ml["cause_confusion"].items()]
    lines += ["", f"Runtime: {res['runtime_s']} s", ""]
    return "\n".join(lines)


def write_reports(res: dict, out_dir: str) -> None:
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "bench.json"), "w") as f:
        json.dump(res, f, indent=2, sort_keys=True)
    with open(os.path.join(out_dir, "bench.md"), "w") as f:
        f.write(to_markdown(res))
