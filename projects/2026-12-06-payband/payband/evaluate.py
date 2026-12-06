"""Benchmark on held-out synthetic seeds (dev seeds 1-3 were used for tuning; never evaluated here).

Measures, per seed:
  1. salary parsing vs ground truth, payband parser vs the naive "first two numbers" parser
  2. repost clustering, pairwise precision/recall, vs exact-string and Jaccard alternatives
  3. salary estimation on disclosed jobs (job-level split), new-company split,
     undisclosed jobs (possible only because the data is synthetic), and a posting-level
     split that leaks reposts into the test set.
"""

from __future__ import annotations

import json
import time
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd

from .baseline_parse import naive_parse
from .dedupe import cluster_postings, exact_key_clusters, norm_company, norm_title, pairwise_scores, strip_boilerplate
from .fx import annual_usd
from .generate import generate
from .model import BackoffMedian, SalaryModel, jobs_frame, metrics
from .salary_parse import parse_salary
from .store import build, connect, ingest_records

EVAL_SEEDS = (11, 12, 13, 14, 15)


def _same(a, b):
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= 1e-6 * max(1.0, abs(b))


def parser_scores(postings, truth, parse_fn) -> dict:
    c = Counter()
    for p in postings:
        t = truth[p["posting_id"]]
        r = parse_fn(p["salary_text"], p["country"])
        if not t["salary_disclosed"]:
            c["undisclosed"] += 1
            c["undisclosed_correct"] += r.status != "parsed"
            continue
        c["disclosed"] += 1
        fields = r.status == "parsed" and r.kind == t["kind"] and r.currency == t["currency"] and r.period == t["period"] \
            and _same(r.min, t["min"]) and _same(r.max, t["max"])
        c["exact"] += fields
        if t["kind"] in ("range", "single"):
            c["point"] += 1
            true_mid = annual_usd((t["min"] + t["max"]) / 2, t["currency"], t["period"])
            if r.status == "parsed" and r.annual_usd_mid is not None:
                c["annual_within_1pct"] += abs(r.annual_usd_mid / true_mid - 1) <= 0.01
                c["annual_off_2x"] += not (0.5 <= r.annual_usd_mid / true_mid <= 2)
            else:
                c["annual_missing"] += 1
    return {
        "disclosed": c["disclosed"],
        "exact_field_accuracy": round(c["exact"] / c["disclosed"], 4),
        "annual_mid_within_1pct": round(c["annual_within_1pct"] / c["point"], 4),
        "annual_mid_off_by_2x_or_more": round(c["annual_off_2x"] / c["point"], 4),
        "undisclosed_correctly_abstained": round(c["undisclosed_correct"] / c["undisclosed"], 4),
    }


def _postings_frame(conn) -> pd.DataFrame:
    df = pd.read_sql_query(
        "SELECT p.*, s.kind, s.annual_usd_mid, s.confidence, jp.job_id AS cluster FROM postings p "
        "JOIN salary_parsed s USING(posting_id) JOIN job_postings jp USING(posting_id) ORDER BY posting_id", conn)
    df["title_norm"] = df["title"].map(norm_title)
    df["company_norm"] = df["company"].map(norm_company)
    df["description"] = df["description"].map(strip_boilerplate)
    df["company_size"] = df["company_size"].fillna("unknown")
    df["labeled"] = df["kind"].isin(["range", "single"]) & (df["confidence"] >= 0.6)
    df["y"] = np.where(df["labeled"], np.log(df["annual_usd_mid"].where(df["labeled"], 1.0)), np.nan)
    return df


def _model_rows(tr, te, models=("global_median", "backoff_median", "ridge_no_company", "ridge", "ridge_job_calibrated")) -> dict:
    out = {}
    y = te["y"].to_numpy()
    if "global_median" in models:
        out["global_median"] = metrics(y, np.full(len(te), tr.loc[tr["labeled"], "y"].median()))
    if "backoff_median" in models:
        out["backoff_median"] = metrics(y, BackoffMedian().fit(tr).predict_log(te))
    for name, use_company, cal in (("ridge_no_company", False, "company"), ("ridge", True, "company"),
                                   ("ridge_job_calibrated", True, "job")):
        if name in models:
            m = SalaryModel(use_company=use_company, calibrate_on=cal).fit(tr)
            p = m.predict(te)
            out[name] = metrics(y, np.log(p["p50"].to_numpy()), p["lo"].to_numpy(), p["hi"].to_numpy())
    return out


def run_seed(seed: int, n_jobs: int = 2000) -> dict:
    postings, truth = generate(n_jobs=n_jobs, seed=seed)
    res: dict = {"seed": seed, "postings": len(postings)}

    res["parse"] = {"payband": parser_scores(postings, truth, parse_salary),
                    "naive": parser_scores(postings, truth, naive_parse)}

    true_job = {p["posting_id"]: truth[p["posting_id"]]["job_id"] for p in postings}
    res["dedupe"] = {
        "containment_0.8_best_match (payband)": pairwise_scores(cluster_postings(postings, 0.8, "containment"), true_job),
        "containment_0.8_single_linkage": pairwise_scores(cluster_postings(postings, 0.8, "containment", margin=None), true_job),
        "jaccard_0.4_single_linkage": pairwise_scores(cluster_postings(postings, 0.4, "jaccard", margin=None), true_job),
        "exact_company_title_location": pairwise_scores(exact_key_clusters(postings), true_job),
    }

    conn = connect()
    ingest_records(conn, postings)
    res["build"] = build(conn)
    jobs = jobs_frame(conn)
    # map each predicted job cluster to its majority true job (for leakage checks and MNAR truth)
    jp = pd.read_sql_query("SELECT * FROM job_postings", conn)
    jp["true_job"] = jp["posting_id"].map(true_job)
    maj = jp.groupby("job_id")["true_job"].agg(lambda s: s.value_counts().index[0])
    jobs["true_job"] = jobs["job_id"].map(maj)
    true_mid = {t["job_id"]: t["job_mid_annual_usd"] for t in truth.values()}
    true_kind = {t["job_id"]: t["job_kind"] for t in truth.values()}

    rng = np.random.default_rng(seed)
    lab = jobs[jobs["labeled"]].reset_index(drop=True)
    test_mask = rng.random(len(lab)) < 0.25
    tr, te = lab[~test_mask], lab[test_mask]
    res["leak_check_job_split"] = {
        "test_jobs": int(len(te)),
        "test_jobs_whose_true_job_is_in_train": int(te["true_job"].isin(set(tr["true_job"])).sum()),
    }
    res["job_split"] = _model_rows(tr, te)

    # undisclosed jobs: no salary in any posting; truth only known because data is synthetic
    und = jobs[jobs["salary_kind"].isna()].copy()
    und["y"] = np.log(und["true_job"].map(true_mid).astype(float))
    und = und[und["true_job"].map(true_kind).isin(["range", "single", "up_to", "from"])]
    full = SalaryModel().fit(lab)
    p = full.predict(und)
    res["undisclosed_jobs"] = {
        "ridge": metrics(und["y"].to_numpy(), np.log(p["p50"].to_numpy()), p["lo"].to_numpy(), p["hi"].to_numpy()),
        "backoff_median": metrics(und["y"].to_numpy(), BackoffMedian().fit(lab).predict_log(und)),
    }

    companies = np.array(sorted(lab["company_norm"].unique()))
    held = set(rng.choice(companies, size=len(companies) // 4, replace=False))
    is_new = lab["company_norm"].isin(held)
    res["new_company_split"] = _model_rows(lab[~is_new], lab[is_new])

    # leaky: posting-level random split, reposts of one job on both sides
    pf = _postings_frame(conn)
    pl = pf[pf["labeled"]].reset_index(drop=True)
    pl["true_job"] = pl["posting_id"].map(true_job)
    pmask = rng.random(len(pl)) < 0.25
    ptr, pte = pl[~pmask], pl[pmask]
    m = SalaryModel().fit(ptr)
    pp = m.predict(pte)
    seen = pte["true_job"].isin(set(ptr["true_job"])).to_numpy()
    y, yp = pte["y"].to_numpy(), np.log(pp["p50"].to_numpy())
    res["posting_split_leaky"] = {
        "all_test_postings": metrics(y, yp, pp["lo"].to_numpy(), pp["hi"].to_numpy()),
        "share_of_test_postings_with_twin_in_train": round(float(seen.mean()), 4),
        "twin_in_train": metrics(y[seen], yp[seen]),
        "no_twin_in_train": metrics(y[~seen], yp[~seen]),
    }
    return res


def _mean(rows, path):
    vals = []
    for r in rows:
        v = r
        for k in path:
            v = v[k]
        vals.append(v)
    return round(float(np.mean(vals)), 4)


def summarize(results: list[dict]) -> dict:
    def walk(d, prefix=()):
        for k, v in d.items():
            if isinstance(v, dict):
                yield from walk(v, prefix + (k,))
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                yield prefix + (k,)

    paths = [p for p in walk(results[0]) if p[0] != "seed"]
    out: dict = {}
    for p in paths:
        d = out
        for k in p[:-1]:
            d = d.setdefault(k, {})
        d[p[-1]] = _mean(results, p)
    return out


def to_markdown(summary: dict, seeds, elapsed: float) -> str:
    s = summary
    L = [f"# payband benchmark", "",
         f"Held-out synthetic seeds {list(seeds)} (2,000 jobs each); numbers are means over seeds. "
         f"Dev seeds 1-3 were used to tune the parser and dedupe threshold and are not included. "
         f"Runtime {elapsed:.0f}s.", "",
         "## 1. Salary parsing", "",
         "| parser | exact fields | annual mid within 1% | annual mid off by >=2x | abstains on undisclosed |",
         "|---|---|---|---|---|"]
    for k in ("payband", "naive"):
        r = s["parse"][k]
        L.append(f"| {k} | {r['exact_field_accuracy']:.3f} | {r['annual_mid_within_1pct']:.3f} | "
                 f"{r['annual_mid_off_by_2x_or_more']:.3f} | {r['undisclosed_correctly_abstained']:.3f} |")
    L += ["", "## 2. Repost clustering (pairwise)", "", "| method | precision | recall | F1 | clusters (true) |", "|---|---|---|---|---|"]
    for k, r in s["dedupe"].items():
        L.append(f"| {k} | {r['precision']:.3f} | {r['recall']:.3f} | {r['f1']:.3f} | {r['pred_clusters']:.0f} ({r['true_clusters']:.0f}) |")

    def table(title, rows, note=""):
        out = ["", f"## {title}", ""] + ([note, ""] if note else [])
        out += ["| model | n | MdAPE | mean abs log err | within 10% | median bias | 80% interval coverage | width hi/lo |",
                "|---|---|---|---|---|---|---|---|"]
        for k, r in rows.items():
            out.append(f"| {k} | {r['n']:.0f} | {r['mdape']:.3f} | {r['mean_abs_log_err']:.3f} | {r['within_10pct']:.3f} | "
                       f"{r['median_bias_pct']:+.3f} | {r.get('coverage', float('nan')):.3f} | {r.get('median_width_ratio', float('nan')):.2f} |")
        return out

    L += table("3. Estimation: disclosed jobs, job-level split", s["job_split"],
               f"Test jobs whose true job is also in train (dedupe misses): "
               f"{s['leak_check_job_split']['test_jobs_whose_true_job_is_in_train']:.1f} of {s['leak_check_job_split']['test_jobs']:.0f} on average.")
    L += table("4. Estimation: companies never seen in training", s["new_company_split"])
    L += table("5. Estimation: jobs that never disclosed pay (synthetic truth)", s["undisclosed_jobs"],
               "Disclosure is missing-not-at-random in the generator (better-paid and non-US jobs disclose less).")
    lk = s["posting_split_leaky"]
    L += table("6. Leaky posting-level split", {"all test postings": lk["all_test_postings"],
                                              "postings whose job twin is in train": lk["twin_in_train"],
                                              "postings with no twin in train": lk["no_twin_in_train"]},
               f"{lk['share_of_test_postings_with_twin_in_train']:.1%} of test postings have a repost of the same job in train.")
    return "\n".join(L) + "\n"


def run(seeds=EVAL_SEEDS, n_jobs: int = 2000, out_dir: str | Path = "reports") -> dict:
    t0 = time.time()
    results = [run_seed(s, n_jobs) for s in seeds]
    summary = summarize(results)
    elapsed = time.time() - t0
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "benchmark.json").write_text(json.dumps({"seeds": list(seeds), "mean": summary, "per_seed": results}, indent=2))
    (out / "benchmark.md").write_text(to_markdown(summary, seeds, elapsed))
    return summary
