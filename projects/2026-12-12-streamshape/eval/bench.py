"""Benchmark streamshape against validate-at-end and close-and-parse.

    python -m eval.bench [--seeds 1 2 3] [--per-mode 150] [--out reports]

Writes reports/results.json and reports/results.md.  All numbers are
measured on the synthetic corpus in eval/corpus.py.
"""
from __future__ import annotations

import argparse
import json
import statistics
import time
from collections import defaultdict
from pathlib import Path

from streamshape import CompiledSchema, StreamGuard, format_path
from streamshape.baseline import close_and_parse, strict_loads, validate_at_end
from streamshape.mock import token_chunks

from .corpus import build, load_schemas

import jsonschema


def leaves(value, path=()):
    if isinstance(value, dict):
        for k, v in value.items():
            yield from leaves(v, path + (k,))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from leaves(v, path + (i,))
    else:
        yield path, value


def lookup(value, path):
    for p in path:
        value = value[p]
    return value


def same(a, b) -> bool:
    return type(a) is type(b) and a == b


def run_guard(compiled, chunks, **kw):
    g = StreamGuard(compiled, **kw)
    for c in chunks:
        if not g.feed(c):
            break
    return g, g.finish()


def pct(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    k = min(len(xs) - 1, max(0, round(q * (len(xs) - 1))))
    return xs[k]


def bench(seeds, per_mode):
    schemas = load_schemas()
    compiled = {k: CompiledSchema(v) for k, v in schemas.items()}
    validators = {k: jsonschema.Draft202012Validator(v) for k, v in schemas.items()}

    per_mode_stats = defaultdict(lambda: {"n": 0, "oracle_rejected": 0, "agree": 0, "agree_exact": 0,
                                          "frac": [], "chars_total": 0, "chars_after": 0})
    trunc = {"n": 0, "flagged_truncated": 0, "cap_parses": 0, "cap_passes_schema": 0,
             "ss_fields": 0, "ss_wrong": 0, "cap_fields": 0, "cap_wrong": 0, "cap_wrong_nonstring": 0,
             "ss_recovered_share": []}
    flick = {"docs": 0, "chunks": 0, "ss_field_events": 0, "ss_wrong": 0,
             "cap_premature_nonstring": 0, "cap_premature_string": 0, "cap_docs_with_premature_nonstring": 0,
             "nonstring_leaves": 0, "string_leaves": 0}
    timing = {"streamshape_s": 0.0, "close_and_parse_s": 0.0, "end_validate_s": 0.0, "chars": 0}
    disagreements = []

    for seed in seeds:
        for i, doc in enumerate(build(seed, per_mode)):
            name, mode, text = doc["schema"], doc["mode"], doc["text"]
            chunks = token_chunks(text, seed * 100003 + i)
            cs = compiled[name]

            if mode == "truncated":
                full = strict_loads(doc["full"])
                g, r = run_guard(cs, chunks)
                trunc["n"] += 1
                trunc["flagged_truncated"] += r.status == "truncated"
                if r.status == "truncated":
                    ss_leaves = list(leaves(r.repair.value))
                    trunc["ss_fields"] += len(ss_leaves)
                    trunc["ss_wrong"] += sum(not same(v, lookup(full, p)) for p, v in ss_leaves)
                    trunc["ss_recovered_share"].append(len(ss_leaves) / max(1, len(list(leaves(full)))))
                cap = close_and_parse(text)
                if cap is not None:
                    trunc["cap_parses"] += 1
                    trunc["cap_passes_schema"] += validators[name].is_valid(cap)
                    for p, v in leaves(cap):
                        try:
                            truth = lookup(full, p)
                        except (KeyError, IndexError, TypeError):
                            truth = object()
                        trunc["cap_fields"] += 1
                        if not same(v, truth):
                            trunc["cap_wrong"] += 1
                            trunc["cap_wrong_nonstring"] += not isinstance(v, str)
                continue

            oracle, _ = validate_at_end(schemas[name], text)
            g, r = run_guard(cs, chunks)
            st = per_mode_stats[mode]
            st["n"] += 1
            rejected = oracle != "valid"
            st["oracle_rejected"] += rejected
            st["agree"] += (r.status != "valid") == rejected
            st["agree_exact"] += r.status == oracle
            if (r.status != "valid") != rejected and len(disagreements) < 10:
                disagreements.append({"mode": mode, "oracle": oracle, "streamshape": r.status, "text": text[:200]})
            if r.status != "valid" and r.chars_to_detection is not None:
                st["frac"].append(r.chars_to_detection / len(text))
                st["chars_total"] += len(text)
                st["chars_after"] += len(text) - r.chars_to_detection

            if mode == "valid":
                final = strict_loads(text)
                # streamshape: every field event, at every depth
                events = []
                t0 = time.perf_counter()
                run_guard(cs, chunks, on_field=events.append, field_depth=99)
                timing["streamshape_s"] += time.perf_counter() - t0
                flick["docs"] += 1
                flick["chunks"] += len(chunks)
                flick["ss_field_events"] += len(events)
                flick["ss_wrong"] += sum(not same(e.value, lookup(final, e.path)) for e in events)
                # close-and-parse after every chunk
                bad_ns, bad_s = set(), set()
                acc = ""
                t0 = time.perf_counter()
                snaps = []
                for c in chunks:
                    acc += c
                    snaps.append(close_and_parse(acc))
                timing["close_and_parse_s"] += time.perf_counter() - t0
                for snap in snaps:
                    if snap is None:
                        continue
                    for p, v in leaves(snap):
                        try:
                            truth = lookup(final, p)
                        except (KeyError, IndexError, TypeError):
                            truth = object()
                        if not same(v, truth):
                            (bad_s if isinstance(v, str) else bad_ns).add(p)
                flick["cap_premature_nonstring"] += len(bad_ns)
                flick["cap_premature_string"] += len(bad_s)
                flick["cap_docs_with_premature_nonstring"] += bool(bad_ns)
                for p, v in leaves(final):
                    flick["string_leaves" if isinstance(v, str) else "nonstring_leaves"] += 1
                t0 = time.perf_counter()
                validate_at_end(schemas[name], text)
                timing["end_validate_s"] += time.perf_counter() - t0
                timing["chars"] += len(text)

    modes = {}
    all_rej_frac = []
    tot_chars = tot_after = 0
    for mode, st in per_mode_stats.items():
        fr = st["frac"]
        if mode != "valid":
            all_rej_frac += fr
            tot_chars += st["chars_total"]
            tot_after += st["chars_after"]
        modes[mode] = {
            "n": st["n"], "oracle_rejected": st["oracle_rejected"],
            "verdict_agreement": round(st["agree"] / st["n"], 4),
            "exact_status_agreement": round(st["agree_exact"] / st["n"], 4),
            "median_frac_read_at_detection": None if not fr else round(statistics.median(fr), 3),
            "mean_frac_read_at_detection": None if not fr else round(statistics.mean(fr), 3),
            "p90_frac_read_at_detection": None if not fr else round(pct(fr, 0.9), 3),
            "chars_not_needed_share": None if not st["chars_total"] else round(st["chars_after"] / st["chars_total"], 3),
        }
    return {
        "config": {"seeds": seeds, "per_mode": per_mode, "chunking": "token_chunks 1-8 chars"},
        "modes": modes,
        "rejected_overall": {
            "docs": len(all_rej_frac),
            "median_frac_read_at_detection": round(statistics.median(all_rej_frac), 3),
            "mean_frac_read_at_detection": round(statistics.mean(all_rej_frac), 3),
            "chars_not_needed_share": round(tot_after / tot_chars, 3),
            "validate_at_end_frac": 1.0,
        },
        "truncation": {
            **{k: v for k, v in trunc.items() if k != "ss_recovered_share"},
            "ss_mean_recovered_share": round(statistics.mean(trunc["ss_recovered_share"]), 3),
        },
        "premature_values": flick,
        "timing": {**timing, "streamshape_us_per_char": round(1e6 * timing["streamshape_s"] / timing["chars"], 2),
                   "close_and_parse_us_per_char": round(1e6 * timing["close_and_parse_s"] / timing["chars"], 2),
                   "end_validate_us_per_char": round(1e6 * timing["end_validate_s"] / timing["chars"], 2)},
        "disagreements": disagreements,
    }


def to_markdown(res) -> str:
    L = ["# streamshape benchmark results", "",
         f"Seeds {res['config']['seeds']}, {res['config']['per_mode']} documents per failure mode per seed, "
         f"chunked into {res['config']['chunking']}. Generated by `python -m eval.bench`.", "",
         "## Rejection: agreement with the oracle and how early", "",
         "| mode | n | oracle rejected | verdict agreement | median read at detection | p90 | chars not needed |",
         "|---|---|---|---|---|---|---|"]
    for mode, m in res["modes"].items():
        def f(x):
            return "–" if x is None else f"{x:.0%}" if isinstance(x, float) and x <= 1 else str(x)
        L.append(f"| {mode} | {m['n']} | {m['oracle_rejected']} | {m['verdict_agreement']:.1%} | "
                 f"{f(m['median_frac_read_at_detection'])} | {f(m['p90_frac_read_at_detection'])} | "
                 f"{f(m['chars_not_needed_share'])} |")
    ro = res["rejected_overall"]
    L += ["", f"All rejected documents ({ro['docs']}): median {ro['median_frac_read_at_detection']:.0%} of the stream read "
          f"at detection (mean {ro['mean_frac_read_at_detection']:.0%}); {ro['chars_not_needed_share']:.0%} of their "
          "characters came after the problem was certain. Validate-at-end reads 100% by construction.", ""]
    t = res["truncation"]
    L += ["## Truncated streams (max_tokens cut)", "",
          f"- streamshape flagged {t['flagged_truncated']}/{t['n']} as truncated; its repaired values contain "
          f"{t['ss_fields']} fields, {t['ss_wrong']} of them wrong (mean {t['ss_mean_recovered_share']:.0%} of the "
          "document's fields recovered).",
          f"- close-and-parse produced an object for {t['cap_parses']}/{t['n']}; {t['cap_passes_schema']} of those "
          f"pass the schema (silently accepted). {t['cap_wrong']} of its {t['cap_fields']} fields are wrong "
          f"({t['cap_wrong_nonstring']} non-string, e.g. a cut number).", ""]
    p = res["premature_values"]
    L += ["## Values shown before they were final (valid documents, every chunk)", "",
          f"- streamshape: {p['ss_field_events']} field events, {p['ss_wrong']} differ from the final value.",
          f"- close-and-parse: {p['cap_premature_nonstring']} non-string leaves (of {p['nonstring_leaves']}) and "
          f"{p['cap_premature_string']} string leaves (of {p['string_leaves']}) were shown with a value that later changed; "
          f"{p['cap_docs_with_premature_nonstring']}/{p['docs']} documents had at least one premature non-string value.", ""]
    tm = res["timing"]
    L += ["## Cost (this machine, CPython)", "",
          f"- streamshape incremental: {tm['streamshape_us_per_char']} µs/char",
          f"- close-and-parse on every chunk: {tm['close_and_parse_us_per_char']} µs/char",
          f"- json.loads + jsonschema once at the end: {tm['end_validate_us_per_char']} µs/char", ""]
    if res["disagreements"]:
        L += ["## Disagreements", "", "```", json.dumps(res["disagreements"], indent=1), "```"]
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    ap.add_argument("--per-mode", type=int, default=150)
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "reports"))
    a = ap.parse_args(argv)
    res = bench(a.seeds, a.per_mode)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "results.json").write_text(json.dumps(res, indent=2) + "\n")
    md = to_markdown(res)
    (out / "results.md").write_text(md)
    print(md)


if __name__ == "__main__":
    main()
