"""Command line: serve the app, materialise an op file, run the benchmark."""
from __future__ import annotations

import argparse
import json
import sys

from .merge import OpError, materialize, validate_op


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="cartsync")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="run the API and web UI")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.add_argument("--db", default="cartsync.db")
    m = sub.add_parser("materialize", help="print the list produced by a JSON file of ops")
    m.add_argument("file")
    b = sub.add_parser("bench", help="run the sync simulator and print a markdown report")
    b.add_argument("--seeds", type=int, default=20)
    b.add_argument("--out")
    args = p.parse_args(argv)

    if args.cmd == "serve":
        import os

        import uvicorn

        os.environ["CARTSYNC_DB"] = args.db
        from .api import create_app

        uvicorn.run(create_app(), host=args.host, port=args.port)
        return 0
    if args.cmd == "materialize":
        with open(args.file, encoding="utf-8") as f:
            data = json.load(f)
        ops = data["ops"] if isinstance(data, dict) else data
        try:
            ops = [validate_op(op) for op in ops]
        except OpError as e:
            print(f"invalid op: {e}", file=sys.stderr)
            return 2
        print(json.dumps(materialize(ops), indent=2, ensure_ascii=False))
        return 0
    if args.cmd == "bench":
        from .sim import report, run_all

        text = report(run_all(seeds=args.seeds), seeds=args.seeds)
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                f.write(text)
        print(text)
        return 0
    return 1
