"""Streaming JSON Schema validation for a documented subset of draft 2020-12.

The validator listens to parser events and reports a violation at the
earliest character after which *no continuation of the stream* could be
valid.  Examples:

* ``"priority": "urg``   with ``enum: [low, normal, high]`` fails at ``u``
* ``"notes``             with ``additionalProperties: false`` fails at ``n``
  if no allowed property starts with ``n``
* ``"qty": "3"``         with ``type: integer`` fails at the opening quote
* a ``title`` longer than ``maxLength`` fails at the first extra character
* ``required`` can only fail at the closing ``}``; ``pattern`` and ``minimum``
  only once the value is complete.

Unknown keywords raise :class:`UnsupportedSchema` instead of being ignored:
silently skipping a constraint would report invalid output as valid.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from .parser import ARRAY, BOOLEAN, NULL, NUMBER, OBJECT, STRING, Listener, format_path

ANNOTATIONS = {"title", "description", "default", "examples", "$schema", "$id", "$comment",
               "$defs", "definitions", "format", "deprecated", "readOnly", "writeOnly"}
SUPPORTED = {"type", "enum", "const", "properties", "required", "additionalProperties", "items",
             "minItems", "maxItems", "minLength", "maxLength", "pattern", "minimum", "maximum",
             "exclusiveMinimum", "exclusiveMaximum", "$ref"}
JSON_TYPES = {"object", "array", "string", "number", "integer", "boolean", "null"}


class UnsupportedSchema(ValueError):
    pass


@dataclass
class Violation:
    path: tuple
    rule: str
    message: str
    offset: int  # index of the character that made the violation certain

    def __str__(self) -> str:
        return f"{format_path(self.path)}: {self.rule}: {self.message} (char {self.offset})"

    def to_dict(self) -> dict:
        return {"path": format_path(self.path), "rule": self.rule, "message": self.message,
                "offset": self.offset}


def kind_of(v: Any) -> str:
    if v is None:
        return NULL
    if isinstance(v, bool):
        return BOOLEAN
    if isinstance(v, (int, float)):
        return NUMBER
    if isinstance(v, str):
        return STRING
    if isinstance(v, list):
        return ARRAY
    if isinstance(v, dict):
        return OBJECT
    raise TypeError(f"not a JSON value: {v!r}")


def json_equal(a: Any, b: Any) -> bool:
    """Equality as JSON Schema defines it: 1 == 1.0, but true != 1."""
    ka, kb = kind_of(a), kind_of(b)
    if ka != kb:
        return False
    if ka == ARRAY:
        return len(a) == len(b) and all(json_equal(x, y) for x, y in zip(a, b))
    if ka == OBJECT:
        return a.keys() == b.keys() and all(json_equal(a[k], b[k]) for k in a)
    return a == b


class Node:
    """A compiled schema node."""

    ANY: "Node"

    def __init__(self):
        self.reject_all = False
        self.types: set | None = None
        self.enum: list | None = None
        self.properties: dict = {}
        self.required: list = []
        self.additional: Any = None  # None = anything, False = forbidden, Node = schema
        self.items: "Node | None" = None
        self.min_items = self.max_items = None
        self.min_length = self.max_length = None
        self.pattern = None
        self.minimum = self.maximum = self.exclusive_minimum = self.exclusive_maximum = None
        self.ref = None
        self._resolved = None

    def resolve(self) -> "Node":
        node = self
        while node.ref is not None:
            node = node._resolved
        return node


Node.ANY = Node()


class CompiledSchema:
    def __init__(self, schema: Any):
        self.document = schema
        self._refs: dict[str, Node] = {}
        self.root = self._compile(schema, "#")

    def _lookup(self, ref: str) -> Any:
        if not ref.startswith("#"):
            raise UnsupportedSchema(f"only local $ref is supported, got {ref!r}")
        target = self.document
        for part in [p for p in ref[1:].split("/") if p]:
            part = part.replace("~1", "/").replace("~0", "~")
            try:
                target = target[part]
            except (KeyError, TypeError):
                raise UnsupportedSchema(f"unresolvable $ref {ref!r}")
        return target

    def _compile(self, s: Any, where: str) -> Node:
        if s is True or (isinstance(s, dict) and not s):
            return Node.ANY
        if s is False:
            n = Node()
            n.reject_all = True
            return n
        if not isinstance(s, dict):
            raise UnsupportedSchema(f"{where}: schema must be an object or boolean")
        unknown = set(s) - SUPPORTED - ANNOTATIONS
        if unknown:
            raise UnsupportedSchema(f"{where}: unsupported keyword(s) {sorted(unknown)}")
        n = Node()
        if "$ref" in s:
            if set(s) - ANNOTATIONS - {"$ref"}:
                raise UnsupportedSchema(f"{where}: $ref next to other constraints is not supported")
            ref = s["$ref"]
            n.ref = ref
            if ref not in self._refs:
                placeholder = Node()
                self._refs[ref] = placeholder
                compiled = self._compile(self._lookup(ref), ref)
                placeholder.__dict__.update(compiled.__dict__)
            n._resolved = self._refs[ref]
            return n
        if "type" in s:
            t = s["type"]
            types = {t} if isinstance(t, str) else set(t)
            if not types <= JSON_TYPES:
                raise UnsupportedSchema(f"{where}: unknown type {t!r}")
            n.types = types
        if "enum" in s:
            n.enum = list(s["enum"])
        if "const" in s:
            n.enum = [s["const"]] if n.enum is None else [v for v in n.enum if json_equal(v, s["const"])]
        for k, sub in s.get("properties", {}).items():
            n.properties[k] = self._compile(sub, f"{where}/properties/{k}")
        n.required = list(s.get("required", []))
        if "additionalProperties" in s:
            ap = s["additionalProperties"]
            n.additional = False if ap is False else (None if ap is True else self._compile(ap, f"{where}/additionalProperties"))
        if "items" in s:
            n.items = self._compile(s["items"], f"{where}/items")
        n.min_items, n.max_items = s.get("minItems"), s.get("maxItems")
        n.min_length, n.max_length = s.get("minLength"), s.get("maxLength")
        if "pattern" in s:
            n.pattern = re.compile(s["pattern"])
        n.minimum, n.maximum = s.get("minimum"), s.get("maximum")
        n.exclusive_minimum, n.exclusive_maximum = s.get("exclusiveMinimum"), s.get("exclusiveMaximum")
        return n


def _type_allows(types: set | None, kind: str) -> bool:
    if types is None:
        return True
    if kind == NUMBER:
        return "number" in types or "integer" in types
    return kind in types


class _VFrame:
    __slots__ = ("node", "path", "kind", "count", "key_node", "keybuf", "key_violation")

    def __init__(self, node, path, kind):
        self.node = node
        self.path = path
        self.kind = kind
        self.count = 0
        self.key_node = None
        self.keybuf = ""
        self.key_violation = None


class StreamValidator(Listener):
    def __init__(self, schema: Any):
        self.schema = schema if isinstance(schema, CompiledSchema) else CompiledSchema(schema)
        self.violations: list[Violation] = []
        self._seen: set = set()
        self._frames: list[_VFrame] = []
        # current string value state
        self._s_node = None
        self._s_len = 0
        self._s_buf: list[str] = []
        self._s_cands = None
        self._value_nodes: dict = {}

    # ---------------------------------------------------------------- helpers
    def _report(self, path, rule, message, offset):
        key = (path, rule)
        if key in self._seen:
            return None
        self._seen.add(key)
        v = Violation(path, rule, message, offset)
        self.violations.append(v)
        return v

    def _node_for_child(self) -> Node:
        if not self._frames:
            return self.schema.root.resolve()
        f = self._frames[-1]
        if f.kind == OBJECT:
            return (f.key_node or Node.ANY).resolve()
        return (f.node.items or Node.ANY).resolve()

    # ----------------------------------------------------------------- events
    def on_start(self, path, kind, offset):
        node = self._node_for_child()
        if self._frames and self._frames[-1].kind == ARRAY:
            af = self._frames[-1]
            af.count += 1
            if af.node.max_items is not None and af.count > af.node.max_items:
                self._report(af.path, "maxItems", f"more than {af.node.max_items} items", offset)
        if node.reject_all:
            self._report(path, "false", "no value is allowed here", offset)
        elif not _type_allows(node.types, kind):
            self._report(path, "type", f"got {kind}, expected {_fmt_types(node.types)}", offset)
        elif node.enum is not None and kind not in {kind_of(v) for v in node.enum}:
            self._report(path, "enum", f"got {kind}, expected one of {_fmt_enum(node.enum)}", offset)
        self._value_nodes[path] = node
        if kind in (OBJECT, ARRAY):
            self._frames.append(_VFrame(node, path, kind))
        elif kind == STRING:
            self._s_node = node
            self._s_len = 0
            self._s_buf = []
            self._s_cands = None
            if node.enum is not None:
                self._s_cands = [v for v in node.enum if isinstance(v, str)]

    def on_key_delta(self, path, ch, offset):
        f = self._frames[-1]
        f.keybuf += ch
        node = f.node
        if node.additional is False and f.key_violation is None:
            if not any(name.startswith(f.keybuf) for name in node.properties):
                f.key_violation = self._report(
                    path + (f.keybuf,), "additionalProperties",
                    f"key {f.keybuf!r}... is not allowed (allowed: {', '.join(node.properties) or 'none'})",
                    offset)

    def on_key(self, path, key, offset):
        f = self._frames[-1]
        node = f.node
        if key in node.properties:
            f.key_node = node.properties[key]
        elif node.additional is False:
            f.key_node = Node.ANY
            if f.key_violation is not None:
                f.key_violation.path = path + (key,)
                f.key_violation.message = (f"key {key!r} is not allowed "
                                           f"(allowed: {', '.join(node.properties) or 'none'})")
            else:
                self._report(path + (key,), "additionalProperties", f"key {key!r} is not allowed", offset)
        elif isinstance(node.additional, Node):
            f.key_node = node.additional
        else:
            f.key_node = Node.ANY
        f.keybuf = ""
        f.key_violation = None

    def on_string_delta(self, path, ch, offset):
        node = self._s_node
        self._s_len += 1
        if node.max_length is not None and self._s_len > node.max_length:
            self._report(path, "maxLength", f"longer than {node.max_length} characters", offset)
        if self._s_cands is not None:
            self._s_buf.append(ch)
            prefix = "".join(self._s_buf)
            self._s_cands = [c for c in self._s_cands if c.startswith(prefix)]
            if not self._s_cands:
                self._report(path, "enum", f"{prefix!r}... matches none of {_fmt_enum(node.enum)}", offset)
                self._s_cands = None  # stop checking

    def on_value(self, path, kind, value, offset):
        node = self._value_nodes.pop(path, None) or Node.ANY
        if kind in (OBJECT, ARRAY):
            self._frames.pop()
        if node.reject_all:
            return
        if kind == STRING:
            n = len(value)
            if node.min_length is not None and n < node.min_length:
                self._report(path, "minLength", f"shorter than {node.min_length} characters", offset)
            if node.pattern is not None and not node.pattern.search(value):
                self._report(path, "pattern", f"{_short(value)!r} does not match {node.pattern.pattern!r}", offset)
        elif kind == NUMBER:
            if node.types is not None and "number" not in node.types and "integer" in node.types:
                if isinstance(value, float) and not value.is_integer():
                    self._report(path, "type", f"{value!r} is not an integer", offset)
            if node.minimum is not None and value < node.minimum:
                self._report(path, "minimum", f"{value!r} < {node.minimum}", offset)
            if node.maximum is not None and value > node.maximum:
                self._report(path, "maximum", f"{value!r} > {node.maximum}", offset)
            if node.exclusive_minimum is not None and value <= node.exclusive_minimum:
                self._report(path, "exclusiveMinimum", f"{value!r} <= {node.exclusive_minimum}", offset)
            if node.exclusive_maximum is not None and value >= node.exclusive_maximum:
                self._report(path, "exclusiveMaximum", f"{value!r} >= {node.exclusive_maximum}", offset)
        elif kind == OBJECT:
            missing = [r for r in node.required if r not in value]
            if missing:
                self._report(path, "required", f"missing {', '.join(missing)}", offset)
        elif kind == ARRAY:
            if node.min_items is not None and len(value) < node.min_items:
                self._report(path, "minItems", f"fewer than {node.min_items} items", offset)
        if node.enum is not None and (path, "enum") not in self._seen:
            if not any(json_equal(value, e) for e in node.enum):
                self._report(path, "enum", f"{_short(value)!r} is not one of {_fmt_enum(node.enum)}", offset)


def _short(v: Any, n: int = 40) -> Any:
    s = v if isinstance(v, str) else repr(v)
    return s if len(s) <= n else s[: n - 3] + "..."


def _fmt_types(types) -> str:
    return " or ".join(sorted(types))


def _fmt_enum(enum) -> str:
    vals = [repr(v) for v in enum]
    return "[" + ", ".join(vals[:8]) + (", ..." if len(vals) > 8 else "") + "]"
