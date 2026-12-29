"""Command line: trigrep index | update | search | explain | bench | gen-corpus."""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

from . import index as ix
from .baseline import literal_query
from .plan import plan
from .search import search


def _cmd_index(a) -> int:
    out = Path(a.output).resolve()
    idx = ix.build(a.root, a.max_bytes, exclude={out})
    size = ix.save(idx, out)
    print(json.dumps({**idx.stats(), "index_bytes": size, "output": str(a.output)}, sort_keys=True))
    return 0


def _cmd_update(a) -> int:
    path = Path(a.index).resolve()
    idx, report = ix.update(ix.load(path), exclude={path})
    size = ix.save(idx, path)
    print(json.dumps({**report.__dict__, "docs": len(idx.docs), "index_bytes": size}, sort_keys=True))
    return 0


def _cmd_search(a) -> int:
    path = Path(a.index).resolve()
    idx = ix.load(path)
    try:
        res = search(idx, a.pattern, a.ignore_case, trust_index=a.trust_index, exclude={path},
                     files_only=a.files)
    except re.error as exc:
        print(f"trigrep: invalid pattern: {exc}", file=sys.stderr)
        return 2
    if a.files:
        for f in res.matched_files:
            print(f)
    elif not a.count:
        for h in res.hits:
            print(f"{h.path}:{h.line_no}:{h.line}")
    if a.count:
        print(len(res.matched_files) if a.files else len(res.hits))
    if a.stats:
        print(json.dumps({"plan": res.plan.reason, "query": str(res.plan.query), **res.stats}, sort_keys=True),
              file=sys.stderr)
    return 0 if res.matched_files else 1


def _cmd_explain(a) -> int:
    re.compile(a.pattern, re.IGNORECASE if a.ignore_case else 0)
    p = plan(a.pattern, a.ignore_case)
    print(f"plan:    {p.reason}")
    print(f"query:   {p.query}")
    print(f"literal: {literal_query(a.pattern, a.ignore_case)}")
    return 0


def _cmd_bench(a) -> int:
    from .bench import run

    rows = run(tuple(a.seeds), a.files, a.repeats, a.out)
    print((Path(a.out) / "bench_summary.md").read_text())
    return 0 if all(r["correct"] for r in rows) else 1


def _cmd_gen(a) -> int:
    from .corpus import generate

    generate(a.root, a.files, a.seed)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="trigrep", description="Trigram-indexed regex search that is never wrong.")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("index", help="index a directory")
    s.add_argument("root")
    s.add_argument("-o", "--output", default="trigrep.tgi")
    s.add_argument("--max-bytes", type=int, default=ix.DEFAULT_MAX_BYTES)
    s.set_defaults(fn=_cmd_index)

    s = sub.add_parser("update", help="re-index only changed files")
    s.add_argument("index")
    s.set_defaults(fn=_cmd_update)

    s = sub.add_parser("search", help="search with a Python regex")
    s.add_argument("index")
    s.add_argument("pattern")
    s.add_argument("-i", "--ignore-case", action="store_true")
    s.add_argument("-l", "--files", action="store_true", help="print matching file names only")
    s.add_argument("-c", "--count", action="store_true", help="print the number of matching lines")
    s.add_argument("--trust-index", action="store_true", help="skip the staleness stat walk")
    s.add_argument("--stats", action="store_true", help="print plan and timings to stderr")
    s.set_defaults(fn=_cmd_search)

    s = sub.add_parser("explain", help="show the trigram query for a pattern")
    s.add_argument("pattern")
    s.add_argument("-i", "--ignore-case", action="store_true")
    s.set_defaults(fn=_cmd_explain)

    s = sub.add_parser("bench", help="run the benchmark")
    s.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    s.add_argument("--files", type=int, default=3000)
    s.add_argument("--repeats", type=int, default=3)
    s.add_argument("--out", default="reports")
    s.set_defaults(fn=_cmd_bench)

    s = sub.add_parser("gen-corpus", help="write a synthetic repo")
    s.add_argument("root")
    s.add_argument("--files", type=int, default=500)
    s.add_argument("--seed", type=int, default=0)
    s.set_defaults(fn=_cmd_gen)

    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
