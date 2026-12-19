"""Command line: compact a tool result, or answer a probe from compacted text.

    python -m toolslim.cli compact samples/orders_payload.json --question "..." --budget 800
    python -m toolslim.cli compact payload.json -q "..." -b 800 --strategy head_noted
    python -m toolslim.cli answer compacted.json --probe '{"kind":"count",...}'
"""

from __future__ import annotations

import argparse
import json
import sys

from .compact import STRATEGIES
from .reader import answer
from .tokens import count_tokens, dumps


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="toolslim", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("compact", help="compact a JSON tool result to a token budget")
    c.add_argument("file", help="JSON file, or - for stdin")
    c.add_argument("-q", "--question", default="")
    c.add_argument("-b", "--budget", type=int, default=1000)
    c.add_argument("-s", "--strategy", default="toolslim", choices=sorted(STRATEGIES))
    c.add_argument("--stats", action="store_true", help="print token counts to stderr")
    a = sub.add_parser("answer", help="answer a structured probe from compacted text")
    a.add_argument("file")
    a.add_argument("--probe", required=True, help="probe JSON")
    args = ap.parse_args(argv)

    raw = sys.stdin.read() if args.file == "-" else open(args.file, encoding="utf-8").read()
    if args.cmd == "compact":
        obj = json.loads(raw)
        out = STRATEGIES[args.strategy](obj, args.question, args.budget)
        print(out)
        if args.stats:
            print(f"tokens: {count_tokens(dumps(obj))} -> {count_tokens(out)} (budget {args.budget})", file=sys.stderr)
        return 0
    got = answer(raw.strip(), json.loads(args.probe))
    print(json.dumps(got))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
