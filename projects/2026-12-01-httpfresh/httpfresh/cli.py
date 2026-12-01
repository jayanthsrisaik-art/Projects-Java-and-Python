"""Command line: ``python -m httpfresh {replay,explain,get}``."""
from __future__ import annotations

import argparse
import json
import sys
import time

from . import policy
from .headers import Headers
from .replay import ScenarioError, format_results, replay_file


def _cmd_replay(args: argparse.Namespace) -> int:
    status = 0
    for path in args.scenarios:
        try:
            name, results = replay_file(path)
        except ScenarioError as exc:
            print(f"{path}: {exc}", file=sys.stderr)
            status = 1
            continue
        if args.json:
            print(json.dumps({"scenario": name, "steps": [r.to_json() for r in results]}, indent=2))
        else:
            sys.stdout.write(format_results(name, results))
    return status


def _parse_header_args(values: list[str]) -> Headers:
    headers = Headers()
    for raw in values:
        name, sep, value = raw.partition(":")
        if not sep:
            raise SystemExit(f"bad header {raw!r}; expected 'Name: value'")
        headers.add(name.strip(), value.strip())
    return headers


def _cmd_explain(args: argparse.Namespace) -> int:
    headers = _parse_header_args(args.header)
    now = time.time()
    received = now - args.received_ago
    report = policy.explain(args.status, headers, received, received, now)
    print(json.dumps(report, indent=2))
    return 0


def _cmd_get(args: argparse.Namespace) -> int:  # pragma: no cover - needs network
    import httpx

    from .cache import Cache
    from .httpx_transport import CacheTransport
    from .store import SQLiteStore

    cache = Cache(store=SQLiteStore(args.db), background="inline")
    with httpx.Client(transport=CacheTransport(cache=cache), timeout=10) as client:
        for _ in range(args.repeat):
            resp = client.get(args.url, headers=_parse_header_args(args.header).items())
            print(resp.status_code, resp.extensions["httpfresh"].status.value, resp.headers.get("cache-status"))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="httpfresh", description="RFC 9111 private HTTP cache")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("replay", help="replay JSON scenarios against a fake clock and scripted origin")
    p.add_argument("scenarios", nargs="+")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_cmd_replay)

    p = sub.add_parser("explain", help="explain storability and freshness of a response")
    p.add_argument("--status", type=int, default=200)
    p.add_argument("--header", "-H", action="append", default=[])
    p.add_argument("--received-ago", type=float, default=0.0, help="seconds since the response arrived")
    p.set_defaults(func=_cmd_explain)

    p = sub.add_parser("get", help="fetch a URL through a persistent SQLite-backed cache")
    p.add_argument("url")
    p.add_argument("--db", default="httpfresh-cache.db")
    p.add_argument("--repeat", type=int, default=2)
    p.add_argument("--header", "-H", action="append", default=[])
    p.set_defaults(func=_cmd_get)

    args = parser.parse_args(argv)
    return args.func(args)
