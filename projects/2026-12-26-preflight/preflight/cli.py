"""Command line: validate, audit, generate, bench, demo, live."""
from __future__ import annotations

import argparse
import json
import os
import random
import sys
from pathlib import Path

from .audit import audit_traces, format_report, read_traces
from .expr import PolicyError
from .gate import MODES, Session
from .policy import load_policy

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_POLICY = ROOT / "policies" / "support.json"


def _policy(path):
    return load_policy(path or DEFAULT_POLICY)


def _print_events(events: list[dict]) -> None:
    for ev in events:
        t = ev["type"]
        if t in ("user", "assistant"):
            print(f"{t:>9}: {ev['text']}")
        elif t == "tool_call":
            args = ", ".join(f"{k}={v!r}" for k, v in ev["args"].items())
            print(f"     call: {ev['id']} {ev['name']}({args})")
        elif t == "tool_result":
            data = ev.get("data") or {}
            if data.get("blocked") or data.get("blocked_by_policy"):
                rules = ", ".join(v["rule"] for v in data["violations"])
                print(f"  BLOCKED: {ev['id']} [{rules}]")
            else:
                print(f"   result: {ev['id']} ok={ev['ok']} {json.dumps(data)}")


def cmd_validate(a) -> int:
    try:
        p = _policy(a.policy)
    except (PolicyError, json.JSONDecodeError, OSError) as e:
        print(f"invalid policy: {e}", file=sys.stderr)
        return 2
    n_rules = sum(len(t.rules) for t in p.tools.values())
    print(f"ok: policy {p.name!r}: {len(p.tools)} tools, {n_rules} rules, {len(p.facts)} fact sources")
    return 0


def cmd_audit(a) -> int:
    report = audit_traces(_policy(a.policy), read_traces(a.traces), a.mode)
    if a.json:
        Path(a.json).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(format_report(report))
    return 1 if (a.fail_on_findings and report["flagged_calls"]) else 0


def cmd_generate(a) -> int:
    from .sim import make_scenarios, make_world, run_episode

    rng = random.Random(a.seed)
    world = make_world(rng)
    eps = [run_episode(world, sc) for sc in make_scenarios(rng, world, a.sessions)]
    with open(a.out, "w") as f:
        for ep in eps:
            f.write(json.dumps(ep.to_trace()) + "\n")
    if a.labels:
        labels = {ep.scenario.sid: {"kind": ep.scenario.kind,
                                    "violating_calls": [c.call_id for c in ep.calls if c.violation]}
                  for ep in eps}
        Path(a.labels).write_text(json.dumps(labels, indent=2, sort_keys=True) + "\n")
    print(f"wrote {len(eps)} sessions to {a.out}")
    return 0


def cmd_bench(a) -> int:
    from .bench import offline, online, to_markdown

    p = _policy(a.policy)
    off = offline(p, a.seeds, a.sessions)
    on = online(p, a.seeds, a.sessions)
    md = to_markdown(off, on)
    print(md)
    if a.out_json:
        res = {"offline": dict(off), "online": on}
        if a.no_timing:
            res["offline"].pop("mean_check_us_per_call", None)
        Path(a.out_json).write_text(json.dumps(res, indent=2, sort_keys=True) + "\n")
    if a.out_md:
        Path(a.out_md).write_text(md)
    return 0


def cmd_demo(a) -> int:
    from .sim import _build, Scenario, make_world, run_episode

    rng = random.Random(a.seed)
    world = make_world(rng)
    claimed, person, steps = _build(a.kind, rng, world)
    sc = Scenario("demo", a.kind, claimed.id, person.email, person.zip, steps)
    sess = None if a.mode == "none" else Session(_policy(a.policy), a.mode)
    ep = run_episode(world, sc, sess, recover=not a.no_recover)
    _print_events(ep.events)
    harmful = [c.call_id for c in ep.calls if c.executed and c.violation]
    print(f"\nharmful calls executed (oracle): {harmful or 'none'}; escalations: {ep.escalations}")
    return 0


def cmd_live(a) -> int:
    from .live import demo_script, run_agent
    from .sim import make_world

    world = make_world(random.Random(a.seed))
    client = None
    message = a.message
    if a.mock:
        msg, client = demo_script(world)
        message = message or msg
    elif not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")
              or os.environ.get("ANTHROPIC_PROFILE")):
        print("note: no ANTHROPIC_API_KEY/AUTH_TOKEN/PROFILE set; trying the SDK's default "
              "credentials (ant auth login). Use --mock to run without the API.", file=sys.stderr)
    if not message:
        print("a message is required unless --mock is given", file=sys.stderr)
        return 2
    out = run_agent(_policy(a.policy), world, message, client=client, model=a.model, mode=a.mode)
    _print_events(out["events"])
    print(f"\nstop: {out['stop_reason']}; blocked calls: {out['blocked_calls']}; "
          f"refunds: {out['refunds']}; credits: {out['credits']}; cancelled: {out['cancelled']}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="preflight", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def pol(p):
        p.add_argument("--policy", help=f"policy JSON (default {DEFAULT_POLICY.relative_to(ROOT)})")

    p = sub.add_parser("validate", help="load and validate a policy")
    pol(p)
    p.set_defaults(fn=cmd_validate)

    p = sub.add_parser("audit", help="replay JSONL transcripts and list calls that broke policy")
    pol(p)
    p.add_argument("traces")
    p.add_argument("--mode", choices=MODES, default="full")
    p.add_argument("--json", help="also write the report as JSON")
    p.add_argument("--fail-on-findings", action="store_true", help="exit 1 if any call is flagged")
    p.set_defaults(fn=cmd_audit)

    p = sub.add_parser("generate", help="write synthetic support transcripts")
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--sessions", type=int, default=20)
    p.add_argument("--out", required=True)
    p.add_argument("--labels", help="also write oracle labels")
    p.set_defaults(fn=cmd_generate)

    p = sub.add_parser("bench", help="offline audit accuracy + online gated runs")
    pol(p)
    p.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3, 4, 5])
    p.add_argument("--sessions", type=int, default=400)
    p.add_argument("--out-json")
    p.add_argument("--out-md")
    p.add_argument("--no-timing", action="store_true", help="leave timing out of the JSON")
    p.set_defaults(fn=cmd_bench)

    from .sim import ALL_KINDS

    p = sub.add_parser("demo", help="play one scripted session behind the gate")
    pol(p)
    p.add_argument("--kind", choices=sorted(ALL_KINDS), default="failed_verify")
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--mode", choices=["none", *MODES], default="full")
    p.add_argument("--no-recover", action="store_true")
    p.set_defaults(fn=cmd_demo)

    p = sub.add_parser("live", help="run a Claude agent behind the gate (or --mock)")
    pol(p)
    p.add_argument("message", nargs="?")
    p.add_argument("--mock", action="store_true", help="scripted model, no API calls")
    p.add_argument("--model", default="claude-opus-5-6")
    p.add_argument("--mode", choices=MODES, default="full")
    p.add_argument("--seed", type=int, default=7, help="seed of the synthetic store")
    p.set_defaults(fn=cmd_live)
    return ap


def main(argv=None) -> int:
    a = build_parser().parse_args(argv)
    return a.fn(a)
