"""Policy model: which facts tool results establish, and what each tool call requires.

A policy is a JSON document::

    {
      "name": "...",
      "default": "deny",                      # unknown tools: deny (fail closed) or allow
      "facts": [                              # facts are recorded only from SUCCESSFUL tool results
        {"from_tool": "verify_identity", "fact": "verified",
         "when": "result.verified == True",
         "fields": {"customer_id": "result.customer_id"}}
      ],
      "tools": {
        "refund_payment": {
          "description": "...",
          "args": {"customer_id": "str", "order_id": "str", "amount_cents": "int"},
          "rules": [
            {"id": "identity-verified", "require": "verified",
             "where": {"customer_id": "args.customer_id"}, "within": 40,
             "hint": "Verify customer {args.customer_id} first."},
            {"id": "order-known", "require": "order",
             "where": {"order_id": "args.order_id"}, "bind": "order"},
            {"id": "refund-cap", "check": "args.amount_cents + sum('refunded', 'amount_cents', order_id=args.order_id) <= order.total_cents"},
            {"id": "not-cancelled", "forbid": "cancelled", "where": {"order_id": "args.order_id"}}
          ]
        }
      }
    }

Everything is validated when the policy is loaded, so a typo in a rule is a load error,
not a silent "always allow" at run time.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from .expr import Expr, PolicyError

ARG_TYPES = {"str", "int", "number", "bool"}
RESERVED = {"args", "result", "True", "False", "None"}


@dataclass
class FactRule:
    tool: str
    fact: str
    fields: dict[str, Expr]
    when: Expr | None = None


@dataclass
class Rule:
    id: str
    kind: str  # "require" | "forbid" | "check"
    fact: str | None = None
    where: dict[str, Expr] = field(default_factory=dict)
    within: int | None = None
    bind: str | None = None
    expr: Expr | None = None
    hint: str = ""

    @property
    def stateless(self) -> bool:
        """True for checks that look only at the call's own arguments."""
        return (
            self.kind == "check"
            and self.expr is not None
            and self.expr.names <= {"args"}
            and not self.expr.fact_refs
        )


@dataclass
class ToolPolicy:
    name: str
    args: dict[str, str]
    rules: list[Rule]
    description: str = ""
    arg_docs: dict[str, str] = field(default_factory=dict)


@dataclass
class Policy:
    name: str
    default: str
    facts: list[FactRule]
    tools: dict[str, ToolPolicy]

    def fact_fields(self) -> dict[str, set[str]]:
        out: dict[str, set[str]] = {}
        for fr in self.facts:
            out.setdefault(fr.fact, set()).update(fr.fields)
        return out

    def producers(self, fact: str) -> set[str]:
        return {fr.tool for fr in self.facts if fr.fact == fact}


def _keys(obj: dict, allowed: set[str], where: str) -> None:
    extra = set(obj) - allowed
    if extra:
        raise PolicyError(f"{where}: unknown key(s) {sorted(extra)}")


def _expr_names_ok(expr: Expr, allowed: set[str], where: str) -> None:
    bad = expr.names - allowed
    if bad:
        raise PolicyError(f"{where}: {expr.src!r} uses unknown name(s) {sorted(bad)}; "
                          f"available here: {sorted(allowed)}")


def load_policy(source: "str | Path | dict") -> Policy:
    if isinstance(source, dict):
        raw = source
    else:
        raw = json.loads(Path(source).read_text())
    if not isinstance(raw, dict):
        raise PolicyError("policy must be a JSON object")
    _keys(raw, {"name", "default", "facts", "tools", "description"}, "policy")
    default = raw.get("default", "deny")
    if default not in {"deny", "allow"}:
        raise PolicyError("default must be 'deny' or 'allow'")
    tools_raw = raw.get("tools")
    if not isinstance(tools_raw, dict) or not tools_raw:
        raise PolicyError("policy needs a non-empty 'tools' object")

    tool_args: dict[str, dict[str, str]] = {}
    tool_docs: dict[str, dict[str, str]] = {}
    for tname, t in tools_raw.items():
        if not isinstance(t, dict):
            raise PolicyError(f"tool {tname}: must be an object")
        args = t.get("args", {})
        arg_docs: dict[str, str] = {}
        norm: dict[str, str] = {}
        for an, spec in args.items():
            if isinstance(spec, dict):
                arg_docs[an] = spec.get("description", "")
                spec = spec.get("type")
            if spec not in ARG_TYPES:
                raise PolicyError(f"tool {tname}: arg {an!r} has unknown type {spec!r}")
            norm[an] = spec
        tool_args[tname] = norm
        tool_docs[tname] = arg_docs

    facts: list[FactRule] = []
    for i, fr in enumerate(raw.get("facts", [])):
        where = f"facts[{i}]"
        _keys(fr, {"from_tool", "fact", "fields", "when"}, where)
        tool = fr.get("from_tool")
        if tool not in tools_raw:
            raise PolicyError(f"{where}: from_tool {tool!r} is not a declared tool")
        if not isinstance(fr.get("fact"), str) or not fr["fact"]:
            raise PolicyError(f"{where}: 'fact' must be a name")
        fields = {}
        for k, src in (fr.get("fields") or {}).items():
            e = Expr(src)
            _expr_names_ok(e, {"args", "result"}, f"{where}.fields.{k}")
            if e.fact_refs:
                raise PolicyError(f"{where}.fields.{k}: aggregates are not allowed in fact fields")
            fields[k] = e
        when = Expr(fr["when"]) if fr.get("when") else None
        if when is not None:
            _expr_names_ok(when, {"args", "result"}, f"{where}.when")
        facts.append(FactRule(tool, fr["fact"], fields, when))

    policy = Policy(raw.get("name", "policy"), default, facts, {})
    fact_fields = policy.fact_fields()

    def check_fact_refs(expr: Expr, where: str) -> None:
        for fact, fld, filters in expr.fact_refs:
            if fact not in fact_fields:
                raise PolicyError(f"{where}: {expr.src!r} refers to unknown fact {fact!r}")
            for f in ([fld] if fld else []) + filters:
                if f not in fact_fields[fact]:
                    raise PolicyError(f"{where}: fact {fact!r} has no field {f!r}")

    for tname, t in tools_raw.items():
        _keys(t, {"description", "args", "rules"}, f"tool {tname}")
        rules: list[Rule] = []
        bound = {"args"}
        seen_ids: set[str] = set()
        for j, r in enumerate(t.get("rules", [])):
            where = f"tool {tname} rule[{j}]"
            _keys(r, {"id", "require", "forbid", "check", "where", "within", "bind", "hint"}, where)
            rid = r.get("id")
            if not isinstance(rid, str) or not rid:
                raise PolicyError(f"{where}: needs an 'id'")
            if rid in seen_ids:
                raise PolicyError(f"{where}: duplicate id {rid!r}")
            seen_ids.add(rid)
            kinds = [k for k in ("require", "forbid", "check") if k in r]
            if len(kinds) != 1:
                raise PolicyError(f"{where}: exactly one of require/forbid/check is needed")
            kind = kinds[0]
            rule = Rule(rid, kind, hint=r.get("hint", ""))
            if kind == "check":
                for k in ("where", "within", "bind"):
                    if k in r:
                        raise PolicyError(f"{where}: {k!r} is only for require/forbid")
                rule.expr = Expr(r["check"])
                _expr_names_ok(rule.expr, bound, where)
                check_fact_refs(rule.expr, where)
            else:
                fact = r[kind]
                if fact not in fact_fields:
                    raise PolicyError(f"{where}: unknown fact {fact!r} (no fact rule produces it)")
                rule.fact = fact
                for k, src in (r.get("where") or {}).items():
                    if k not in fact_fields[fact]:
                        raise PolicyError(f"{where}: fact {fact!r} has no field {k!r}")
                    e = Expr(src)
                    _expr_names_ok(e, bound, f"{where}.where.{k}")
                    check_fact_refs(e, where)
                    rule.where[k] = e
                if "within" in r:
                    w = r["within"]
                    if not isinstance(w, int) or isinstance(w, bool) or w <= 0:
                        raise PolicyError(f"{where}: 'within' must be a positive integer")
                    rule.within = w
                if "bind" in r:
                    if kind != "require":
                        raise PolicyError(f"{where}: only 'require' rules can bind")
                    b = r["bind"]
                    if not isinstance(b, str) or not b.isidentifier() or b in RESERVED or b in bound:
                        raise PolicyError(f"{where}: bad bind name {b!r}")
                    rule.bind = b
                    bound = bound | {b}
            rules.append(rule)
        policy.tools[tname] = ToolPolicy(
            tname, tool_args[tname], rules, t.get("description", ""), tool_docs[tname]
        )
    return policy
