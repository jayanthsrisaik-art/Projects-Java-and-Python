"""Baselines that streamshape is measured against.

1. ``close_and_parse`` -- the common UI trick for streamed JSON: on every
   chunk, take the accumulated text, close any open string/brackets, complete
   a dangling literal, and ``json.loads`` it.  It shows partial values, but a
   consumer cannot tell ``"amount": 12`` (still streaming) from the final
   ``"amount": 1250``.

2. ``validate_at_end`` -- buffer everything, then ``json.loads`` +
   ``jsonschema`` once the stream has finished.  Correct, but a problem is
   only known after the last character.
"""
from __future__ import annotations

import json
from typing import Any


def _reject_constant(name):
    raise ValueError(f"non-standard JSON constant {name}")


def strict_loads(text: str) -> Any:
    """json.loads without NaN/Infinity (the language streamshape accepts)."""
    return json.loads(text, parse_constant=_reject_constant)


def close_and_parse(text: str) -> Any:
    """Best-effort parse of a JSON prefix.  Returns None if nothing parses."""
    stack: list[str] = []
    in_str = False
    esc = False
    for ch in text:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append(ch)
        elif ch in "}]":
            if stack:
                stack.pop()
    s = text
    if in_str:
        if esc:
            s = s[:-1]
        # drop an incomplete \uXXXX escape
        bs = s.rfind("\\u")
        if bs != -1 and len(s) - bs < 6 and (bs == 0 or s[bs - 1] != "\\"):
            s = s[:bs]
        s += '"'
    closers = "".join("}" if c == "{" else "]" for c in reversed(stack))
    for candidate in _candidates(s):
        try:
            return strict_loads(candidate + closers)
        except ValueError:
            continue
    return None


def _candidates(s: str):
    t = s.rstrip()
    yield t
    # dangling literal: complete it, as streaming UIs commonly do
    for word in ("true", "false", "null"):
        for k in range(1, len(word)):
            if t.endswith(word[:k]) and (len(t) == k or not t[-k - 1].isalnum()):
                yield t + word[k:]
    # trailing comma / colon / partial number pieces
    u = t
    while u and u[-1] in ",.eE+-":
        u = u[:-1].rstrip()
        yield u
    # an object key without a value (with or without its colon): drop it
    k = u[:-1].rstrip() if u.endswith(":") else u
    if k.endswith('"'):
        cut = _drop_trailing_key(k)
        if cut is not None:
            yield cut


def _drop_trailing_key(t: str):
    # find the opening quote of the last string and check it follows { or ,
    i = len(t) - 2
    while i >= 0:
        if t[i] == '"' and (i == 0 or t[i - 1] != "\\"):
            break
        i -= 1
    if i < 0:
        return None
    before = t[:i].rstrip()
    if before.endswith(","):
        return before[:-1]
    if before.endswith("{"):
        return before
    return None


def validate_at_end(schema: Any, text: str) -> tuple[str, list[str]]:
    """Returns (status, messages) with status valid | invalid | syntax_error."""
    import jsonschema

    try:
        value = strict_loads(text)
    except ValueError as e:
        return "syntax_error", [str(e)]
    v = jsonschema.Draft202012Validator(schema)
    errs = sorted(v.iter_errors(value), key=lambda e: list(e.path))
    if errs:
        return "invalid", [f"{list(e.path)}: {e.message}" for e in errs]
    return "valid", []
