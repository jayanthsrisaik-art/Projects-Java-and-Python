"""The gate: decide whether a proposed tool call may run, from what the session has established.

A :class:`Session` keeps the facts that successful tool results produced (never what the
model *said*), and checks each proposed call against the tool's rules.

Modes (the two weaker ones are the baselines used in the benchmark):

``full``       every rule, evaluated against recorded facts (preflight)
``stateless``  only checks that look at the call's own arguments, plus the argument schema
``sequence``   "tool X must have been called before tool Y": a ``require`` rule passes if any
               tool that produces the fact was called earlier, whatever its arguments or result
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from .expr import EvalError, Unbound, render
from .policy import Policy

MODES = ("stateless", "sequence", "full")
_TYPES = {"str": (str,), "int": (int,), "number": (int, float), "bool": (bool,)}


@dataclass
class Fact:
    name: str
    fields: dict[str, Any]
    at: int           # event index of the tool result that established it
    source_call: str  # tool call id


@dataclass
class Violation:
    rule: str
    message: str
    hint: str = ""
    values: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = {"rule": self.rule, "message": self.message}
        if self.hint:
            d["hint"] = self.hint
        if self.values:
            d["values"] = self.values
        return d


@dataclass
class Decision:
    tool: str
    violations: list[Violation]
    skipped: list[str] = field(default_factory=list)

    @property
    def allowed(self) -> bool:
        return not self.violations

    def to_dict(self) -> dict:
        return {
            "tool": self.tool,
            "allowed": self.allowed,
            "violations": [v.to_dict() for v in self.violations],
            "skipped": self.skipped,
        }


def _type_ok(value: Any, typ: str) -> bool:
    if isinstance(value, bool) and typ != "bool":
        return False
    return isinstance(value, _TYPES[typ])


class Session:
    """Per-conversation state. Feed it every event with :meth:`observe`."""

    def __init__(self, policy: Policy, mode: str = "full"):
        if mode not in MODES:
            raise ValueError(f"mode must be one of {MODES}")
        self.policy = policy
        self.mode = mode
        self.facts: list[Fact] = []
        self.t = 0                       # number of events observed so far
        self.pending: dict[str, tuple[str, dict]] = {}
        self.calls_made: Counter[str] = Counter()
        self.warnings: list[str] = []

    # ---------------------------------------------------------------- facts
    def _match(self, fact: str, where: dict) -> list[Fact]:
        return [
            f for f in self.facts
            if f.name == fact and all(f.fields.get(k) == v for k, v in where.items())
        ]

    def _aggregate(self, func: str, fact: str, fld: str | None, where: dict) -> Any:
        rows = self._match(fact, where)
        if func == "count":
            return len(rows)
        total = 0
        for r in rows:
            v = r.fields.get(fld)
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                raise EvalError(f"sum over {fact}.{fld}: non-numeric value {v!r}")
            total += v
        return total

    # ---------------------------------------------------------------- check
    def check(self, tool: str, args: Any) -> Decision:
        """Decide on a proposed call. Does not change the session."""
        tp = self.policy.tools.get(tool)
        if tp is None:
            if self.policy.default == "allow":
                return Decision(tool, [])
            return Decision(tool, [Violation("unknown-tool", f"tool {tool!r} is not in the policy")])
        if not isinstance(args, dict):
            return Decision(tool, [Violation("args-schema", "arguments must be an object")])
        schema = []
        for name, typ in tp.args.items():
            if name not in args:
                schema.append(Violation("args-schema", f"missing argument {name!r}"))
            elif not _type_ok(args[name], typ):
                schema.append(Violation("args-schema", f"argument {name!r} must be {typ}, got {args[name]!r}"))
        for name in sorted(set(args) - set(tp.args)):
            schema.append(Violation("args-schema", f"unexpected argument {name!r}"))
        if schema:
            return Decision(tool, schema)

        env: dict[str, Any] = {"args": args}
        violations: list[Violation] = []
        skipped: list[str] = []
        for rule in tp.rules:
            if self.mode == "stateless" and not rule.stateless:
                continue
            if self.mode == "sequence" and rule.kind != "require" and not rule.stateless:
                continue
            try:
                v = self._eval_rule(rule, env)
            except Unbound as e:
                skipped.append(rule.id)   # depends on a binding whose rule already failed
                continue
            except EvalError as e:
                v = Violation(rule.id, f"could not evaluate: {e}")  # fail closed
            if v is not None:
                v.hint = render(rule.hint, env) if rule.hint else ""
                violations.append(v)
        return Decision(tool, violations, skipped)

    def _eval_rule(self, rule, env: dict) -> Violation | None:
        if rule.kind == "check":
            values: dict[str, Any] = {}
            ok = rule.expr.eval(env, self._aggregate, values)
            if ok is True:
                return None
            return Violation(rule.id, f"check failed: {rule.expr.src}", values=values)

        if self.mode == "sequence":
            producers = self.policy.producers(rule.fact)
            if any(self.calls_made[p] for p in producers):
                return None
            return Violation(rule.id, f"none of {sorted(producers)} was called before")

        where = {k: e.eval(env, self._aggregate) for k, e in rule.where.items()}
        matches = self._match(rule.fact, where)
        desc = f"{rule.fact}({', '.join(f'{k}={v!r}' for k, v in where.items())})"
        if rule.kind == "forbid":
            if matches:
                return Violation(rule.id, f"forbidden fact exists: {desc}")
            return None
        fresh = [m for m in matches if rule.within is None or self.t - m.at <= rule.within]
        if not fresh:
            if matches:
                age = self.t - max(m.at for m in matches)
                return Violation(rule.id, f"{desc} is stale: established {age} events ago, "
                                          f"limit {rule.within}")
            return Violation(rule.id, f"no {desc} established by a successful tool result")
        if rule.bind:
            env[rule.bind] = dict(fresh[-1].fields)
        return None

    # -------------------------------------------------------------- observe
    def observe(self, event: dict) -> None:
        """Record one transcript event (user, assistant, tool_call, tool_result)."""
        self.t += 1
        kind = event.get("type")
        if kind == "tool_call":
            self.pending[event["id"]] = (event["name"], event.get("args") or {})
            self.calls_made[event["name"]] += 1
        elif kind == "tool_result":
            call = self.pending.pop(event["id"], None)
            if call is None:
                self.warnings.append(f"result for unknown call {event['id']!r}")
                return
            if not event.get("ok"):
                return
            name, args = call
            env = {"args": args, "result": event.get("data") or {}}
            for fr in self.policy.facts:
                if fr.tool != name:
                    continue
                try:
                    if fr.when is not None and fr.when.eval(env) is not True:
                        continue
                    fields = {k: e.eval(env) for k, e in fr.fields.items()}
                except EvalError as e:
                    self.warnings.append(f"fact {fr.fact} from {event['id']}: {e}")
                    continue
                self.facts.append(Fact(fr.fact, fields, self.t, event["id"]))


class Gate:
    """Factory for sessions sharing one policy."""

    def __init__(self, policy: Policy, mode: str = "full"):
        self.policy, self.mode = policy, mode

    def session(self) -> Session:
        return Session(self.policy, self.mode)
