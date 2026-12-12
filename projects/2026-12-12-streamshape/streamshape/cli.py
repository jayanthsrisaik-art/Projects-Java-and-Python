"""Command line interface.

  streamshape check SCHEMA INPUT [--chunk-seed N]   validate a recorded output as if streamed
  streamshape watch SCHEMA INPUT [--delay S]        print fields the moment they are final
  streamshape demo                                  offline retry loop with a scripted model
  streamshape live SCHEMA --prompt TEXT             stream a real Claude tool call (needs anthropic + credentials)
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .guard import StreamGuard, check_text, run_tool_call
from .mock import ScriptedModel, token_chunks
from .parser import format_path

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


def _load(p: str):
    return json.loads(Path(p).read_text())


def cmd_check(a) -> int:
    schema = _load(a.schema)
    text = Path(a.input).read_text()
    if text.endswith("\n") and not a.keep_newline:
        text = text[:-1]  # files end with a newline; a model's tool input does not
    res = check_text(schema, text, token_chunks(text, a.chunk_seed), stop_on_violation=not a.all)
    out = res.to_dict()
    out["chars_total"] = len(text)
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if res.ok else 1


def cmd_watch(a) -> int:
    schema = _load(a.schema)
    text = Path(a.input).read_text().rstrip("\n")

    def on_field(ev):
        mark = "ok " if ev.valid else "BAD"
        print(f"[char {ev.offset + 1:>5}] {mark} {format_path(ev.path)} = {json.dumps(ev.value, ensure_ascii=False)[:70]}")

    g = StreamGuard(schema, on_field=on_field)
    for c in token_chunks(text, a.chunk_seed):
        if a.delay:
            time.sleep(a.delay)
        if not g.feed(c):
            break
    r = g.finish()
    print(f"status: {r.status}" + (f" at char {r.chars_to_detection} of {len(text)}" if r.chars_to_detection else ""))
    for v in r.violations:
        print("  " + str(v))
    if r.error:
        print("  " + r.error)
    return 0 if r.ok else 1


def cmd_demo(a) -> int:
    schema = _load(SAMPLES / "schemas" / "create_ticket.json")
    bad = (SAMPLES / "outputs" / "create_ticket_extra_key_first.json").read_text().rstrip("\n")
    good = (SAMPLES / "outputs" / "create_ticket_valid.json").read_text().rstrip("\n")
    model = ScriptedModel([bad, good])
    outcome = run_tool_call(model, schema, "Open a ticket for the attached email.")
    for i, (att, call) in enumerate(zip(outcome.attempts, model.calls), 1):
        r = att.result
        print(f"attempt {i}: {r.status}; model produced {call['produced']} of {call['length']} chars")
        for v in r.violations:
            print(f"  {v}")
        if call["feedback"]:
            print(f"  feedback sent: {call['feedback'][-1]}")
    print("result:", json.dumps(outcome.value, ensure_ascii=False) if outcome.ok else "failed")
    return 0 if outcome.ok else 1


def cmd_live(a) -> int:
    from .anthropic_adapter import AnthropicToolModel

    schema = _load(a.schema)
    model = AnthropicToolModel(schema.get("title", "tool"), schema.get("description", ""), schema, model=a.model)
    outcome = run_tool_call(model, schema, a.prompt, max_attempts=a.attempts)
    for i, att in enumerate(outcome.attempts, 1):
        print(f"attempt {i}: {att.result.status} after {att.chars_streamed} chars")
        for v in att.result.violations:
            print(f"  {v}")
    print(json.dumps(outcome.value, indent=2, ensure_ascii=False) if outcome.ok else "failed")
    return 0 if outcome.ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="streamshape", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("schema")
    c.add_argument("input")
    c.add_argument("--chunk-seed", type=int, default=0)
    c.add_argument("--all", action="store_true", help="keep reading after the first violation")
    c.add_argument("--keep-newline", action="store_true")
    c.set_defaults(fn=cmd_check)
    w = sub.add_parser("watch")
    w.add_argument("schema")
    w.add_argument("input")
    w.add_argument("--chunk-seed", type=int, default=0)
    w.add_argument("--delay", type=float, default=0.0)
    w.set_defaults(fn=cmd_watch)
    d = sub.add_parser("demo")
    d.set_defaults(fn=cmd_demo)
    lv = sub.add_parser("live")
    lv.add_argument("schema")
    lv.add_argument("--prompt", required=True)
    lv.add_argument("--model", default="claude-opus-5-5")
    lv.add_argument("--attempts", type=int, default=3)
    lv.set_defaults(fn=cmd_live)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
