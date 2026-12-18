"""Command line: solve a JSON household, run the benchmark, or serve the app.

    python -m rentfair solve samples/flat3.json
    python -m rentfair bench --households 2000 --seed 0
    python -m rentfair serve --port 8000
"""
from __future__ import annotations

import argparse
import json
import sys

from . import core


def money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}{cents // 100:,}.{cents % 100:02d}"


def format_solution(data: dict) -> str:
    names = [m["name"] for m in data["members"]]
    bids = [m["bids_cents"] for m in data["members"]]
    rooms = data["rooms"]
    rent = data["rent_cents"]
    cur = data.get("currency", "USD")
    sol = core.solve(bids, rent)
    out = [f"{data.get('name', 'household')}: rent {money(rent)} {cur}, {len(names)} rooms", ""]
    w = max(len(x) for x in names + rooms + ["housemate"])
    out.append(f"{'housemate':<{w}}  {'room':<{w}}  {'price':>10}  {'surplus':>10}")
    for i, name in enumerate(names):
        j = sol.room_of[i]
        out.append(f"{name:<{w}}  {rooms[j]:<{w}}  {money(sol.prices_cents[j]):>10}  {money(sol.utilities_cents[i]):>10}")
    out.append("")
    out.append(f"total {money(sum(sol.prices_cents))}; max envy {sol.max_envy_cents} cent(s)")
    eq = core.equal_split_prices(len(names), rent)
    out.append(f"equal split would leave max envy {money(core.max_envy(bids, sol.room_of, eq))}")
    mb = core.mean_bid_prices(bids, rent)
    out.append(f"mean-bid pricing would leave max envy {money(core.max_envy(bids, sol.room_of, mb))}")
    for wmsg in sol.warnings:
        out.append(f"warning: {wmsg}")
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="rentfair")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("solve", help="solve a household JSON file")
    s.add_argument("path")
    b = sub.add_parser("bench", help="compare rules on synthetic households")
    b.add_argument("--households", type=int, default=2000)
    b.add_argument("--seed", type=int, default=0)
    b.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    v = sub.add_parser("serve", help="run the web app")
    v.add_argument("--host", default="127.0.0.1")
    v.add_argument("--port", type=int, default=8000)
    v.add_argument("--db", default="rentfair.db")
    args = ap.parse_args(argv)

    if args.cmd == "solve":
        with open(args.path) as f:
            data = json.load(f)
        try:
            sys.stdout.write(format_solution(data))
        except core.BidError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        return 0
    if args.cmd == "bench":
        from . import bench

        rep = bench.evaluate(args.households, args.seed)
        sys.stdout.write(json.dumps(rep, indent=2, default=str) + "\n" if args.json else bench.to_markdown(rep))
        return 0
    import uvicorn

    from .api import create_app

    uvicorn.run(create_app(args.db), host=args.host, port=args.port)
    return 0
