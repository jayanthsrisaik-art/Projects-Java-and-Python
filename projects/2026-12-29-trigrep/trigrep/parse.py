"""A parser for the Python ``re`` syntax that the planner understands.

It produces a small AST whose *language* over-approximates the pattern's: every
string the real regex can match is in the AST's language (after folding).  That
is all the planner needs, so zero-width assertions become the empty string,
backreferences become "anything", and lazy/possessive/atomic forms are treated
like their greedy counterparts.  Folding (see ``fold.py``) is applied here, so
character sets in the AST are already folded.

Anything the parser does not understand raises :class:`Unsupported`; the
searcher then falls back to scanning every file, which is slow but correct.
The pattern is always compiled with ``re`` first, so invalid patterns raise
``re.error`` and never reach this module.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass

from .fold import fold_char

CLASS_LIMIT = 10  # larger character classes are treated as "any character"


class Unsupported(Exception):
    """The planner cannot analyse this pattern; scan everything instead."""


# ----------------------------------------------------------------- AST nodes
@dataclass(frozen=True)
class Node:
    kind: str  # empty | chars | any | cat | alt | rep | unknown
    chars: frozenset = frozenset()
    kids: tuple = ()
    lo: int = 0
    hi: int | None = None  # None = unbounded

    def __str__(self) -> str:
        if self.kind in ("empty", "any", "unknown"):
            return self.kind
        if self.kind == "chars":
            return "[" + "".join(sorted(self.chars)) + "]"
        if self.kind == "rep":
            return f"rep({self.kids[0]},{self.lo},{self.hi})"
        return f"{self.kind}(" + ",".join(str(k) for k in self.kids) + ")"


EMPTY = Node("empty")
ANY = Node("any")
UNKNOWN = Node("unknown")


def chars_node(cs: set[str]) -> Node:
    return ANY if len(cs) > CLASS_LIMIT else Node("chars", chars=frozenset(cs))


def cat(kids: list[Node]) -> Node:
    kids = [k for k in kids if k.kind != "empty"]
    if not kids:
        return EMPTY
    return kids[0] if len(kids) == 1 else Node("cat", kids=tuple(kids))


def alt(kids: list[Node]) -> Node:
    return kids[0] if len(kids) == 1 else Node("alt", kids=tuple(kids))


# --------------------------------------------------------------------- parser
_SIMPLE_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "f": "\f", "v": "\v", "a": "\a"}
_CLASS_ESCAPES = set("dDwWsS")
_ZERO_WIDTH = set("bBAZ")
_FLAG_LETTERS = set("aiLmsux")


def parse(pattern: str, ignorecase: bool = False) -> Node:
    return _Parser(pattern, ignorecase).parse()


class _Parser:
    def __init__(self, pattern: str, ignorecase: bool):
        self.s = pattern
        self.i = 0
        self.icase = ignorecase

    # helpers -----------------------------------------------------------------
    def peek(self, k: int = 0) -> str | None:
        j = self.i + k
        return self.s[j] if j < len(self.s) else None

    def take(self) -> str:
        c = self.s[self.i]
        self.i += 1
        return c

    def eat(self, text: str) -> bool:
        if self.s.startswith(text, self.i):
            self.i += len(text)
            return True
        return False

    # grammar -------------------------------------------------------------------
    def parse(self) -> Node:
        self._leading_flags()
        node = self._alternation()
        if self.i != len(self.s):
            raise Unsupported(f"unexpected {self.s[self.i]!r} at {self.i}")
        return node

    def _leading_flags(self) -> None:
        # Global inline flags such as (?i) or (?im) must lead the pattern.
        while self.s.startswith("(?", self.i):
            j = self.i + 2
            letters = ""
            while j < len(self.s) and self.s[j] in _FLAG_LETTERS:
                letters += self.s[j]
                j += 1
            if j < len(self.s) and self.s[j] == ")" and letters:
                self._apply_flags(letters, on=True)
                self.i = j + 1
            else:
                return

    def _apply_flags(self, letters: str, on: bool) -> None:
        if "x" in letters and on:
            raise Unsupported("verbose (?x) patterns are not analysed")
        if "i" in letters:
            self.icase = on

    def _alternation(self) -> Node:
        branches = [self._concat()]
        while self.peek() == "|":
            self.take()
            branches.append(self._concat())
        return alt(branches)

    def _concat(self) -> Node:
        items: list[Node] = []
        while self.peek() is not None and self.peek() not in "|)":
            atom = self._atom()
            items.append(self._quantified(atom))
        return cat(items)

    def _quantified(self, atom: Node) -> Node:
        while True:
            c = self.peek()
            if c == "*":
                self.take()
                lo, hi = 0, None
            elif c == "+":
                self.take()
                lo, hi = 1, None
            elif c == "?":
                self.take()
                lo, hi = 0, 1
            elif c == "{":
                bounds = self._brace()
                if bounds is None:
                    return atom
                lo, hi = bounds
            else:
                return atom
            if self.peek() in ("?", "+"):  # lazy / possessive: same language
                self.take()
            atom = Node("rep", kids=(atom,), lo=lo, hi=hi)

    def _brace(self) -> tuple[int, int | None] | None:
        # Python treats a "{" that is not a well-formed quantifier as a literal.
        j = self.s.find("}", self.i)
        if j < 0:
            return None
        body = self.s[self.i + 1 : j]
        if "," in body:
            a, b = body.split(",", 1)
            if not (a == "" or a.isdigit()) or not (b == "" or b.isdigit()):
                return None
            if a == "" and b == "" and body != ",":
                return None
            if body == ",":
                return None
            lo = int(a) if a else 0
            hi = int(b) if b else None
        else:
            if not body.isdigit():
                return None
            lo = hi = int(body)
        self.i = j + 1
        return lo, hi

    def _atom(self) -> Node:
        c = self.take()
        if c == "(":
            return self._group()
        if c == "[":
            return self._class()
        if c == ".":
            return ANY
        if c in "^$":
            return EMPTY
        if c == "\\":
            return self._escape()
        return self._literal(c)

    def _literal(self, c: str) -> Node:
        if self.icase and not c.isascii():
            return ANY  # Unicode case equivalences are not modelled: be safe
        return Node("chars", chars=frozenset((fold_char(c),)))

    def _group(self) -> Node:
        if not self.eat("?"):
            return self._group_body()
        if self.eat(":") or self.eat(">"):
            return self._group_body()
        if self.eat("=") or self.eat("!") or self.eat("<=") or self.eat("<!"):
            self._group_body()  # lookaround: zero width, extra constraint ignored
            return EMPTY
        if self.eat("P<") or self.eat("<"):  # named group
            self.i = self.s.index(">", self.i) + 1
            return self._group_body()
        if self.eat("P="):
            self.i = self.s.index(")", self.i) + 1
            return UNKNOWN  # named backreference
        if self.eat("#"):
            self.i = self.s.index(")", self.i) + 1
            return EMPTY
        if self.peek() == "(":
            raise Unsupported("conditional groups are not analysed")
        # scoped flags: (?i:...), (?-i:...), (?i-s:...)
        j = self.i
        while j < len(self.s) and (self.s[j] in _FLAG_LETTERS or self.s[j] == "-"):
            j += 1
        if j < len(self.s) and self.s[j] == ":":
            spec = self.s[self.i : j]
            on, _, off = spec.partition("-")
            saved = self.icase
            self._apply_flags(on, True)
            if "i" in off:
                self.icase = False
            self.i = j + 1
            node = self._group_body()
            self.icase = saved
            return node
        raise Unsupported(f"group syntax at {self.i}")

    def _group_body(self) -> Node:
        node = self._alternation()
        if not self.eat(")"):
            raise Unsupported("unbalanced group")
        return node

    def _escape(self) -> Node:
        c = self.take()
        if c in _CLASS_ESCAPES:
            return ANY
        if c in _ZERO_WIDTH:
            return EMPTY
        if c.isdigit():
            octal = self._octal(c)
            if octal is not None:
                return self._literal(octal)
            while self.peek() is not None and self.peek().isdigit():
                self.take()
            return UNKNOWN  # numbered backreference
        return self._literal(self._escaped_char(c))

    def _octal(self, first: str) -> str | None:
        if first == "0":
            digits = first
            while len(digits) < 3 and self.peek() is not None and self.peek() in "01234567":
                digits += self.take()
            return chr(int(digits, 8))
        nxt = self.s[self.i : self.i + 2]
        if first in "01234567" and len(nxt) == 2 and all(d in "01234567" for d in nxt):
            self.i += 2
            return chr(int(first + nxt, 8))
        return None

    def _escaped_char(self, c: str) -> str:
        if c in _SIMPLE_ESCAPES:
            return _SIMPLE_ESCAPES[c]
        if c == "x":
            return self._hex(2)
        if c == "u":
            return self._hex(4)
        if c == "U":
            return self._hex(8)
        if c == "N":
            if not self.eat("{"):
                raise Unsupported("bad \\N")
            close = self.s.index("}", self.i)
            name = self.s[self.i : close]
            self.i = close + 1
            return unicodedata.lookup(name)
        if c.isascii() and c.isalnum():
            raise Unsupported(f"escape \\{c}")
        return c

    def _hex(self, n: int) -> str:
        digits = self.s[self.i : self.i + n]
        self.i += n
        return chr(int(digits, 16))

    # character classes ------------------------------------------------------
    def _class(self) -> Node:
        negated = self.eat("^")
        members: set[str] = set()
        wide = False  # contains \d, \w, ... or a huge range
        first = True
        while True:
            c = self.peek()
            if c is None:
                raise Unsupported("unterminated class")
            if c == "]" and not first:
                self.take()
                break
            first = False
            lo = self._class_char()
            if lo is None:
                wide = True
                continue
            if self.peek() == "-" and self.peek(1) not in ("]", None):
                self.take()
                hi = self._class_char()
                if hi is None:
                    raise Unsupported("range to class escape")
                if ord(hi) - ord(lo) > 4 * CLASS_LIMIT:
                    wide = True
                else:
                    members.update(chr(o) for o in range(ord(lo), ord(hi) + 1))
            else:
                members.add(lo)
        if negated or wide:
            return ANY
        if self.icase:
            if any(not m.isascii() for m in members):
                return ANY
        return chars_node({fold_char(m) for m in members})

    def _class_char(self) -> str | None:
        c = self.take()
        if c != "\\":
            return c
        e = self.take()
        if e in _CLASS_ESCAPES:
            return None
        if e == "b":
            return "\b"
        if e.isdigit():
            octal = self._octal(e)
            if octal is None:
                raise Unsupported("digit escape in class")
            return octal
        return self._escaped_char(e)
