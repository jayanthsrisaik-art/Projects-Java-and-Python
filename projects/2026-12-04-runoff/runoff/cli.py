"""Command line: tabulate a CVR file, or serve the web app.

    python -m runoff tabulate samples/council_cvr.csv --max-skips 1 --seed council-2026
    python -m runoff tabulate samples/council_cvr.csv --json
    python -m runoff serve --db runoff.db --port 8000
"""

from __future__ import annotations

import argparse
import json
import sys

from .cvr import candidates_in, read_cvr
from .tabulate import REASONS, Result, Rules, tabulate


def render(res: Result) -> str:
    lines = []
    lines.append(f"ballots: {res.ballots_total}  (undervotes, no marks: {res.undervotes})")
    skips = "unlimited" if res.rules.max_skips is None else str(res.rules.max_skips)
    lines.append(f"rules: max consecutive skips={skips}, overvote exhausts, "
                 f"tie-break seed={res.rules.tiebreak_seed!r}")
    names = res.candidates
    width = max(len(n) for n in names + ["exhausted:" + r for r in REASONS]) + 2
    header = "".ljust(width) + "".join(f"R{r.number}".rjust(7) for r in res.rounds)
    lines.append("")
    lines.append(header)
    for n in names:
        cells = "".join((str(r.tallies[n]) if n in r.tallies else "-").rjust(7) for r in res.rounds)
        lines.append(n.ljust(width) + cells)
    for reason in REASONS:
        cells = "".join(str(r.exhausted[reason]).rjust(7) for r in res.rounds)
        lines.append(("exhausted:" + reason).ljust(width) + cells)
    lines.append("continuing".ljust(width) + "".join(str(r.continuing_ballots).rjust(7) for r in res.rounds))
    lines.append("to win (>50%)".ljust(width) + "".join(str(r.threshold).rjust(7) for r in res.rounds))
    lines.append("")
    for r in res.rounds:
        if r.eliminated:
            moved = ", ".join(f"{k} +{v}" for k, v in r.transfers.items()) or "no ballots"
            tb = ""
            if r.tiebreak:
                t = r.tiebreak
                how = (f"previous round {t['decided_by_round']}" if t["method"] == "previous_round"
                       else f"lot among {', '.join(t['lot_among'])}")
                tb = f" [tie {', '.join(t['tied'])}; decided by {how}]"
            lines.append(f"round {r.number}: eliminate {r.eliminated}{tb} -> {moved}")
    last = res.rounds[-1]
    share = last.tallies.get(res.winner, 0)
    lines.append(f"WINNER: {res.winner} with {share} of {last.continuing_ballots} continuing "
                 f"ballots in round {last.number}")
    lines.append(f"first-choice plurality leader: {res.plurality_winner or 'tie'}")
    lines.append(f"Condorcet winner: {res.condorcet_winner or 'none (cycle or tie)'}")
    if res.condorcet_winner and res.condorcet_winner != res.winner:
        lines.append("NOTE: the IRV winner is not the candidate who beats every rival head-to-head")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="runoff")
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("tabulate", help="count a cast-vote-record CSV")
    t.add_argument("cvr")
    t.add_argument("--candidates", help="comma-separated list; unknown names become errors")
    t.add_argument("--max-skips", default="1",
                   help="consecutive skipped ranks tolerated, or 'none' (default 1)")
    t.add_argument("--seed", default="runoff", help="published tie-break lot seed")
    t.add_argument("--json", action="store_true")
    s = sub.add_parser("serve", help="run the web app")
    s.add_argument("--db", default="runoff.db")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    args = ap.parse_args(argv)

    if args.cmd == "serve":
        import uvicorn

        from .api import create_app
        uvicorn.run(create_app(args.db), host=args.host, port=args.port)
        return 0

    _, ballots = read_cvr(args.cvr)
    cands = [c.strip() for c in args.candidates.split(",")] if args.candidates else candidates_in(ballots)
    max_skips = None if args.max_skips.lower() == "none" else int(args.max_skips)
    try:
        res = tabulate(ballots, cands, Rules(max_skips=max_skips, tiebreak_seed=args.seed))
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(json.dumps(res.to_dict(), indent=2) if args.json else render(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
