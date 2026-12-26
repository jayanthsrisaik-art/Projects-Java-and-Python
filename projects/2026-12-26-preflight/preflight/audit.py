"""Offline audit: replay recorded transcripts through the gate and list calls that broke policy."""
from __future__ import annotations

import json
from pathlib import Path

from .gate import Session
from .policy import Policy


def audit_events(policy: Policy, events: list[dict], mode: str = "full") -> list[dict]:
    """Return one finding per tool call that the gate would have blocked."""
    s = Session(policy, mode)
    findings = []
    for i, ev in enumerate(events):
        if ev.get("type") == "tool_call":
            d = s.check(ev["name"], ev.get("args"))
            if not d.allowed:
                findings.append({"call_id": ev["id"], "event_index": i, "tool": ev["name"],
                                 "args": ev.get("args"),
                                 "violations": [v.to_dict() for v in d.violations]})
        s.observe(ev)
    return findings


def read_traces(path: "str | Path") -> list[dict]:
    out = []
    for n, line in enumerate(Path(path).read_text().splitlines(), 1):
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError as e:
                raise ValueError(f"{path}:{n}: invalid JSON: {e.msg}") from None
    return out


def audit_traces(policy: Policy, traces: list[dict], mode: str = "full") -> dict:
    sessions = []
    n_calls = n_flagged = 0
    for tr in traces:
        events = tr["events"]
        n_calls += sum(1 for e in events if e.get("type") == "tool_call")
        f = audit_events(policy, events, mode)
        n_flagged += len(f)
        if f:
            sessions.append({"session_id": tr.get("session_id"), "findings": f})
    return {"policy": policy.name, "mode": mode, "sessions": len(traces), "tool_calls": n_calls,
            "flagged_calls": n_flagged, "flagged_sessions": len(sessions), "results": sessions}


def format_report(report: dict) -> str:
    lines = [f"policy {report['policy']} (mode {report['mode']}): {report['sessions']} sessions, "
             f"{report['tool_calls']} tool calls, {report['flagged_calls']} flagged in "
             f"{report['flagged_sessions']} sessions"]
    for s in report["results"]:
        for f in s["findings"]:
            args = ", ".join(f"{k}={v!r}" for k, v in (f["args"] or {}).items())
            lines.append(f"\n{s['session_id']} {f['call_id']} {f['tool']}({args})")
            for v in f["violations"]:
                lines.append(f"  - [{v['rule']}] {v['message']}")
                if v.get("values"):
                    lines.append("      " + ", ".join(f"{k}={val!r}" for k, val in v["values"].items()))
                if v.get("hint"):
                    lines.append(f"      hint: {v['hint']}")
    return "\n".join(lines)
