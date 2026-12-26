"""A small, safe expression language for policy rules.

Expressions are parsed with :mod:`ast` and only a whitelist of node types is
accepted: literals, names, attribute access on dicts (``args.order_id``),
arithmetic (+, -, *), comparisons, ``and``/``or``/``not`` and two aggregate
functions over recorded facts::

    sum('refunded', 'amount_cents', order_id=args.order_id)
    count('cancelled', order_id=args.order_id)

Nothing is ever passed to ``eval``.
"""
from __future__ import annotations

import ast
import operator
import re
from typing import Any, Callable

FUNCS = {"sum", "count"}


class PolicyError(ValueError):
    """The policy file is invalid (raised at load time)."""


class EvalError(Exception):
    """An expression could not be evaluated (missing field, bad types...)."""


class Unbound(EvalError):
    """The expression references a name that is not bound (yet)."""

    def __init__(self, name: str):
        super().__init__(f"name {name!r} is not bound")
        self.name = name


_ALLOWED = (
    ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.USub,
    ast.BinOp, ast.Add, ast.Sub, ast.Mult, ast.Compare, ast.Eq, ast.NotEq,
    ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn, ast.Name, ast.Load,
    ast.Attribute, ast.Constant, ast.Call, ast.keyword, ast.List, ast.Tuple,
)

_BINOPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul}
_CMPOPS = {
    ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
    ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b,
}

# An aggregate callback: (func, fact_name, field_or_None, where_dict) -> number
Aggregator = Callable[[str, str, "str | None", dict], Any]


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _path(node: ast.AST) -> str:
    return ast.unparse(node)


class Expr:
    """A parsed, validated expression."""

    def __init__(self, src: str):
        if not isinstance(src, str) or not src.strip():
            raise PolicyError(f"expression must be a non-empty string, got {src!r}")
        self.src = src
        try:
            tree = ast.parse(src, mode="eval")
        except SyntaxError as e:
            raise PolicyError(f"bad expression {src!r}: {e.msg}") from None
        self.fact_refs: list[tuple[str, "str | None", list[str]]] = []
        for node in ast.walk(tree):
            if not isinstance(node, _ALLOWED):
                raise PolicyError(f"{src!r}: {type(node).__name__} is not allowed")
            if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
                raise PolicyError(f"{src!r}: private attribute {node.attr!r}")
            if isinstance(node, ast.Call):
                self._check_call(node)
        self.tree = tree
        call_funcs = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
        self.names = {
            n.id for n in ast.walk(tree)
            if isinstance(n, ast.Name) and id(n) not in call_funcs
        }

    def _check_call(self, node: ast.Call) -> None:
        if not isinstance(node.func, ast.Name) or node.func.id not in FUNCS:
            raise PolicyError(f"{self.src!r}: only {sorted(FUNCS)} may be called")
        want = 2 if node.func.id == "sum" else 1
        if len(node.args) != want or not all(
            isinstance(a, ast.Constant) and isinstance(a.value, str) for a in node.args
        ):
            raise PolicyError(
                f"{self.src!r}: {node.func.id}() takes {want} string literal "
                f"argument(s) (fact name{', field' if want == 2 else ''}) plus keyword filters"
            )
        if any(k.arg is None for k in node.keywords):
            raise PolicyError(f"{self.src!r}: **kwargs is not allowed")
        fact = node.args[0].value
        field = node.args[1].value if want == 2 else None
        self.fact_refs.append((fact, field, [k.arg for k in node.keywords]))

    # ------------------------------------------------------------------ eval
    def eval(self, env: dict, agg: "Aggregator | None" = None,
             trace: "dict | None" = None) -> Any:
        """Evaluate. ``trace`` (optional) collects leaf values for explanations."""
        return _Evaluator(env, agg, trace).ev(self.tree.body)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Expr({self.src!r})"


class _Evaluator:
    def __init__(self, env: dict, agg, trace):
        self.env, self.agg, self.trace = env, agg, trace

    def note(self, node: ast.AST, value: Any) -> Any:
        if self.trace is not None:
            self.trace[_path(node)] = value
        return value

    def ev(self, node: ast.AST) -> Any:
        m = getattr(self, "ev_" + type(node).__name__)
        return m(node)

    def ev_Constant(self, node):
        return node.value

    def ev_List(self, node):
        return [self.ev(e) for e in node.elts]

    ev_Tuple = ev_List

    def ev_Name(self, node):
        if node.id not in self.env:
            raise Unbound(node.id)
        return self.env[node.id]

    def ev_Attribute(self, node):
        base = self.ev(node.value)
        if not isinstance(base, dict) or node.attr not in base:
            raise EvalError(f"{_path(node)} is missing")
        return self.note(node, base[node.attr])

    def ev_BoolOp(self, node):
        if isinstance(node.op, ast.And):
            for v in node.values:
                if not self.ev(v):
                    return False
            return True
        for v in node.values:
            if self.ev(v):
                return True
        return False

    def ev_UnaryOp(self, node):
        v = self.ev(node.operand)
        if isinstance(node.op, ast.Not):
            return not v
        if not _is_number(v):
            raise EvalError(f"cannot negate {v!r}")
        return -v

    def ev_BinOp(self, node):
        a, b = self.ev(node.left), self.ev(node.right)
        if not (_is_number(a) and _is_number(b)):
            raise EvalError(f"{_path(node)}: arithmetic needs numbers, got {a!r} and {b!r}")
        return _BINOPS[type(node.op)](a, b)

    def ev_Compare(self, node):
        left = self.ev(node.left)
        for op, comp in zip(node.ops, node.comparators):
            right = self.ev(comp)
            try:
                ok = _CMPOPS[type(op)](left, right)
            except TypeError:
                raise EvalError(f"{_path(node)}: cannot compare {left!r} and {right!r}") from None
            if not ok:
                return False
            left = right
        return True

    def ev_Call(self, node):
        if self.agg is None:
            raise EvalError("aggregates are not available here")
        func = node.func.id
        fact = node.args[0].value
        field = node.args[1].value if func == "sum" else None
        where = {k.arg: self.ev(k.value) for k in node.keywords}
        return self.note(node, self.agg(func, fact, field, where))


_TEMPLATE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_.]*)\}")


def render(template: str, env: dict) -> str:
    """Fill ``{args.customer_id}``-style placeholders; unknown ones stay as-is."""

    def sub(m: re.Match) -> str:
        cur: Any = env
        for part in m.group(1).split("."):
            if not isinstance(cur, dict) or part not in cur:
                return m.group(0)
            cur = cur[part]
        return str(cur)

    return _TEMPLATE.sub(sub, template)
