"""Build the A-vs-B comparison report from two sets of run records."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Iterable, Sequence

from . import stats
from .io import Case, Record

RELIABLE_PASS = 0.8
RELIABLE_FAIL = 0.2


def _counts(records: Iterable[Record]) -> tuple[str, dict[str, stats.Counts], dict]:
    names = set()
    passes: dict[str, int] = defaultdict(int)
    total: dict[str, int] = defaultdict(int)
    seen = set()
    errors = 0
    served = Counter()
    for r in records:
        names.add(r.variant)
        key = (r.case_id, r.sample)
        if key in seen:
            raise ValueError(f"duplicate record for case {r.case_id!r} sample {r.sample}")
        seen.add(key)
        total[r.case_id] += 1
        passes[r.case_id] += int(r.passed)
        errors += r.error is not None
        served[r.served_by or "unknown"] += 1
    if len(names) != 1:
        raise ValueError(f"a run file must hold exactly one variant, found {sorted(names)}")
    return names.pop(), {c: (passes[c], total[c]) for c in total}, {"errors": errors, "served_by": dict(served)}


def _bucket(ra: float, rb: float) -> str:
    if ra >= RELIABLE_PASS and rb <= RELIABLE_FAIL:
        return "regression"
    if ra <= RELIABLE_FAIL and rb >= RELIABLE_PASS:
        return "fix"
    if ra == rb == 1.0:
        return "both_pass"
    if ra == rb == 0.0:
        return "both_fail"
    if abs(rb - ra) >= 0.4:
        return "shift_up" if rb > ra else "shift_down"
    return "similar"


def compare(
    cases: Sequence[Case],
    records_a: Iterable[Record],
    records_b: Iterable[Record],
    alpha: float = 0.05,
    margin: float | None = None,
    mde: float = 0.05,
    n_boot: int = 5000,
    n_perm: int = 20000,
    seed: int = 0,
) -> dict:
    name_a, ca, meta_a = _counts(records_a)
    name_b, cb, meta_b = _counts(records_b)
    case_ids = [c.id for c in cases]
    known = set(case_ids)
    unknown = sorted((set(ca) | set(cb)) - known)
    if unknown:
        raise ValueError(f"records reference cases not in the case file: {unknown[:5]}")
    used = [cid for cid in case_ids if cid in ca and cid in cb]
    missing = {"only_a": [c for c in case_ids if c in ca and c not in cb],
               "only_b": [c for c in case_ids if c in cb and c not in ca],
               "neither": [c for c in case_ids if c not in ca and c not in cb]}
    if len(used) < 2:
        raise ValueError("need at least 2 cases run under both variants")

    a = [ca[c] for c in used]
    b = [cb[c] for c in used]
    diffs = stats.case_diffs(a, b)
    d = stats.mean(diffs)
    lo, hi = stats.bootstrap_ci(diffs, alpha, n_boot, seed)
    p, p_method = stats.signflip_test(a, b, n_perm, seed)
    naive_d, naive_p, naive_ci = stats.naive_pooled_z(a, b)

    # Both the case bootstrap CI and the sign-flip test must agree. The percentile bootstrap is
    # slightly liberal with few cases (see reports/calibration.md); the sign-flip test holds level.
    if lo > 0 and p < alpha:
        verdict = "B_BETTER"
    elif hi < 0 and p < alpha:
        verdict = "B_WORSE"
    else:
        verdict = "NO_DETECTABLE_DIFFERENCE"
    noninferior = None if margin is None else lo > -margin

    buckets: dict[str, list[str]] = defaultdict(list)
    for cid, xa, xb in zip(used, a, b):
        buckets[_bucket(stats.rate(xa), stats.rate(xb))].append(cid)

    flaky = {
        "A": sorted(c for c in used if 0 < ca[c][0] < ca[c][1]),
        "B": sorted(c for c in used if 0 < cb[c][0] < cb[c][1]),
    }

    by_tag: dict[str, list[int]] = defaultdict(list)
    tags_of = {c.id: c.tags for c in cases}
    for i, cid in enumerate(used):
        for t in tags_of[cid] or ("(untagged)",):
            by_tag[t].append(i)
    tags = {}
    for t in sorted(by_tag):
        idx = by_tag[t]
        td = [diffs[i] for i in idx]
        tlo, thi = stats.bootstrap_ci(td, alpha, max(1000, n_boot // 5), seed)
        tp, _ = stats.signflip_test([a[i] for i in idx], [b[i] for i in idx], n_perm, seed)
        tags[t] = {
            "n_cases": len(idx),
            "rate_a": round(stats.mean([stats.rate(a[i]) for i in idx]), 4),
            "rate_b": round(stats.mean([stats.rate(b[i]) for i in idx]), 4),
            "diff": round(stats.mean(td), 4),
            "ci": [round(tlo, 4), round(thi, 4)],
            "p": tp,
        }
    if tags:
        adj = stats.holm({t: v["p"] for t, v in tags.items()})
        for t, v in tags.items():
            v["p"] = round(v["p"], 6)
            v["p_holm"] = round(adj[t], 6)

    diff_sd = stats.sd(diffs)
    samples_a = sorted({x[1] for x in a})
    samples_b = sorted({x[1] for x in b})
    return {
        "variant_a": name_a,
        "variant_b": name_b,
        "n_cases": len(used),
        "samples_per_case": {"A": samples_a, "B": samples_b},
        "missing_cases": {k: v for k, v in missing.items() if v},
        "rate_a": round(stats.mean([stats.rate(x) for x in a]), 4),
        "rate_b": round(stats.mean([stats.rate(x) for x in b]), 4),
        "diff": round(d, 4),
        "alpha": alpha,
        "ci": [round(lo, 4), round(hi, 4)],
        "signflip_p": round(p, 6),
        "signflip_method": p_method,
        "discordant_cases": sum(1 for x in diffs if x != 0),
        "verdict": verdict,
        "margin": margin,
        "noninferior": noninferior,
        "naive_pooled": {"diff": round(naive_d, 4), "p": round(naive_p, 6),
                         "ci": [round(naive_ci[0], 4), round(naive_ci[1], 4)]},
        "per_case_diff_sd": round(diff_sd, 4),
        "cases_needed_for_mde": {"mde": mde, "cases": stats.cases_needed(diff_sd, mde, alpha)},
        "buckets": {k: sorted(v) for k, v in sorted(buckets.items())},
        "flaky_cases": flaky,
        "by_tag": tags,
        "run_health": {"A": meta_a, "B": meta_b},
    }


def gate_failed(report: dict) -> bool:
    """CI gate: fail when B is measurably worse or misses the non-inferiority margin."""
    if report["verdict"] == "B_WORSE":
        return True
    return report["noninferior"] is False


def _pct(x: float) -> str:
    return f"{100 * x:+.1f} pp" if x == x else "n/a"


def render_text(r: dict) -> str:
    lvl = int(round(100 * (1 - r["alpha"])))
    ks = lambda v: "/".join(map(str, r["samples_per_case"][v]))  # noqa: E731
    out = [
        f"evalpair: {r['variant_b']} (B) vs {r['variant_a']} (A)",
        f"cases: {r['n_cases']}   samples per case: A={ks('A')} B={ks('B')}",
        f"pass rate (mean over cases): A {100 * r['rate_a']:.1f}%   B {100 * r['rate_b']:.1f}%",
        f"difference B-A: {_pct(r['diff'])}   {lvl}% CI [{_pct(r['ci'][0])}, {_pct(r['ci'][1])}] (case bootstrap)",
        f"paired sign-flip p = {r['signflip_p']:.4g} ({r['signflip_method']}), discordant cases: {r['discordant_cases']}",
        f"VERDICT: {r['verdict']}",
    ]
    if r["margin"] is not None:
        out.append(f"non-inferiority at margin {100 * r['margin']:.1f} pp: {'PASS' if r['noninferior'] else 'FAIL'}")
    n = r["naive_pooled"]
    out.append(
        f"(naive pooled-sample z-test, for contrast: p = {n['p']:.4g}, CI [{_pct(n['ci'][0])}, {_pct(n['ci'][1])}])"
    )
    need = r["cases_needed_for_mde"]
    if need["cases"]:
        out.append(f"cases needed to detect {100 * need['mde']:.0f} pp at 80% power: ~{need['cases']}")
    out.append("")
    out.append("by tag (p: paired sign-flip; Holm: adjusted for the number of tags):")
    out.append("  tag                   n     A       B      diff    CI                      p      Holm")
    for t, v in r["by_tag"].items():
        out.append(
            f"  {t:<18} {v['n_cases']:>4}  {100 * v['rate_a']:5.1f}%  {100 * v['rate_b']:5.1f}%  "
            f"{_pct(v['diff']):>9}  {'[' + _pct(v['ci'][0]) + ', ' + _pct(v['ci'][1]) + ']':<22} "
            f"{v['p']:.4f}  {v['p_holm']:.4f}{'  *' if v['p_holm'] < r['alpha'] else ''}"
        )
    b = r["buckets"]
    out.append("")
    for key, label in (("regression", "regressions (A reliable pass -> B reliable fail)"),
                       ("fix", "fixes (A reliable fail -> B reliable pass)"),
                       ("shift_down", "shifted down >= 40 pp"), ("shift_up", "shifted up >= 40 pp")):
        ids = b.get(key, [])
        out.append(f"{label}: {len(ids)}" + (f"  {', '.join(ids[:12])}{' ...' if len(ids) > 12 else ''}" if ids else ""))
    out.append(f"flaky cases (mixed outcomes across samples): A {len(r['flaky_cases']['A'])}, B {len(r['flaky_cases']['B'])}")
    for v in ("A", "B"):
        h = r["run_health"][v]
        if h["errors"]:
            out.append(f"WARNING: {h['errors']} failed calls in run {v} (counted as failures)")
        if len(h["served_by"]) > 1:
            out.append(f"WARNING: run {v} was served by several models: {h['served_by']}")
    for k, ids in r["missing_cases"].items():
        out.append(f"WARNING: {len(ids)} cases excluded ({k}): {', '.join(ids[:8])}")
    return "\n".join(out)
