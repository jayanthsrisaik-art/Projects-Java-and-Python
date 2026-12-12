"""Incremental (push) JSON parser.

Feed it text in chunks of any size -- one character, one model token, a whole
document -- and it reports structure as soon as it is certain:

* ``on_start(path, kind, offset)``      a value began; its JSON type is known
* ``on_key_delta(path, ch, offset)``    one more decoded character of an object key
* ``on_key(path, key, offset)``         an object key is complete
* ``on_string_delta(path, ch, offset)`` one more decoded character of a string value
* ``on_value(path, kind, value, offset)`` a value is complete (scalars and containers)

``offset`` is the 0-based index, in the whole stream, of the character that
made the event certain, so events do not depend on how the text was chunked.

The accepted language is exactly what ``json.loads`` accepts with the
non-standard constants (``NaN``, ``Infinity``) rejected.  Duplicate object
keys are rejected by default because a model that emits a key twice has
produced an ambiguous answer (``json.loads`` silently keeps the last one).
"""
from __future__ import annotations

import copy
import codecs
from dataclasses import dataclass, field
from typing import Any, Iterable

Path = tuple  # tuple[str | int, ...]

WS = frozenset(" \t\n\r")
DIGITS = frozenset("0123456789")
HEX = frozenset("0123456789abcdefABCDEF")
ESCAPES = {'"': '"', "\\": "\\", "/": "/", "b": "\b", "f": "\f", "n": "\n", "r": "\r", "t": "\t"}
LITERALS = {"t": ("true", True, "boolean"), "f": ("false", False, "boolean"), "n": ("null", None, "null")}

# kinds reported in on_start / on_value
OBJECT, ARRAY, STRING, NUMBER, BOOLEAN, NULL = "object", "array", "string", "number", "boolean", "null"


def format_path(path: Iterable) -> str:
    """('items', 0, 'qty') -> '$.items[0].qty'"""
    out = "$"
    for p in path:
        if isinstance(p, int):
            out += f"[{p}]"
        elif p.isidentifier():
            out += "." + p
        else:
            out += "[" + repr(p) + "]"
    return out


class JSONStreamError(ValueError):
    def __init__(self, message: str, offset: int):
        super().__init__(f"{message} at offset {offset}")
        self.message = message
        self.offset = offset


class JSONSyntaxError(JSONStreamError):
    """The text so far cannot be the prefix of any valid JSON document."""


class IncompleteJSON(JSONStreamError):
    """The stream ended before the document was complete (e.g. max_tokens)."""


class Listener:
    """No-op base class; subclass and override what you need."""

    def on_start(self, path, kind, offset):
        pass

    def on_key_delta(self, path, ch, offset):
        pass

    def on_key(self, path, key, offset):
        pass

    def on_string_delta(self, path, ch, offset):
        pass

    def on_value(self, path, kind, value, offset):
        pass


# container frame states
_O_KEY_OR_END, _O_KEY, _O_COLON, _O_VALUE, _O_AFTER = range(5)
_A_VALUE_OR_END, _A_VALUE, _A_AFTER = range(5, 8)
# scalar modes
_M_STRUCT, _M_STRING, _M_NUMBER, _M_LITERAL = range(4)
# number grammar states
_N_SIGN, _N_ZERO, _N_INT, _N_DOT, _N_FRAC, _N_E, _N_ESIGN, _N_EXP = range(8)
_N_ACCEPT = frozenset((_N_ZERO, _N_INT, _N_FRAC, _N_EXP))


class _Frame:
    __slots__ = ("kind", "container", "state", "key", "index", "path", "keys")

    def __init__(self, kind, container, path):
        self.kind = kind
        self.container = container
        self.path = path
        self.key = None
        self.index = 0
        self.keys = set()
        self.state = _O_KEY_OR_END if kind == OBJECT else _A_VALUE_OR_END


@dataclass
class Repair:
    """Best-effort view of a truncated document.

    ``value`` holds only values that were fully received (plus partial strings
    when requested); ``incomplete`` lists every path that may still have been
    growing when the stream stopped."""

    value: Any
    incomplete: list = field(default_factory=list)
    partial_scalar: tuple | None = None  # (path, kind, text_so_far)


class IncrementalParser:
    def __init__(self, listeners: Iterable[Listener] = (), reject_duplicate_keys: bool = True):
        self.listeners = list(listeners)
        self.reject_duplicate_keys = reject_duplicate_keys
        self.offset = 0  # number of characters consumed
        self.stack: list[_Frame] = []
        self.root: Any = None
        self.started = False
        self.done = False
        self.error: JSONSyntaxError | None = None
        self._mode = _M_STRUCT
        # string state
        self._is_key = False
        self._buf: list[str] = []
        self._esc = 0  # 0 none, 1 after backslash, 2 in \u
        self._hex = ""
        self._high: int | None = None  # pending high surrogate
        # number / literal state
        self._nstate = 0
        self._lit = None
        self._litpos = 0
        self._decoder = None

    # ------------------------------------------------------------------ API
    def feed(self, chunk: str) -> None:
        if self.error:
            raise self.error
        step = self._step
        try:
            for ch in chunk:
                step(ch)
                self.offset += 1
        except JSONSyntaxError as e:
            self.error = e
            raise

    def feed_bytes(self, data: bytes) -> None:
        """UTF-8 bytes; a code point split across calls is handled."""
        if self._decoder is None:
            self._decoder = codecs.getincrementaldecoder("utf-8")()
        self.feed(self._decoder.decode(data))

    def finish(self) -> Any:
        """Signal end of stream; return the parsed value or raise."""
        if self.error:
            raise self.error
        if self._decoder is not None:
            try:
                self.feed(self._decoder.decode(b"", final=True))
            except UnicodeDecodeError:
                raise IncompleteJSON("stream ended inside a UTF-8 sequence", self.offset)
        if self._mode == _M_NUMBER and not self.stack and self._nstate in _N_ACCEPT:
            self.offset -= 1  # attribute the completion to the number's last digit
            self._end_number()
            self.offset += 1
        if not self.done:
            if not self.started:
                raise IncompleteJSON("empty document", self.offset)
            raise IncompleteJSON(f"stream ended inside {format_path(self.current_path())}", self.offset)
        return self.root

    def current_path(self) -> Path:
        if not self.stack:
            return ()
        f = self.stack[-1]
        if self._mode in (_M_STRING, _M_NUMBER, _M_LITERAL) and not self._is_key:
            return f.path + ((f.key,) if f.kind == OBJECT else (f.index,))
        return f.path

    def snapshot(self, partial_strings: bool = False) -> Any:
        """Copy of everything received so far.

        Complete scalars and started containers are included.  An in-progress
        number or literal is never included (``12`` may become ``1250``).  An
        in-progress string value is included only if ``partial_strings``."""
        if not self.started:
            return None
        if not self.stack:
            if self.done:
                return copy.deepcopy(self.root)
            if partial_strings and self._mode == _M_STRING:
                return self._partial_text()
            return None
        value = copy.deepcopy(self.root)
        if partial_strings and self._mode == _M_STRING and not self._is_key:
            target = value
            f = self.stack[-1]
            for p in f.path:
                target = target[p]
            if f.kind == OBJECT:
                target[f.key] = self._partial_text()
            else:
                target.append(self._partial_text())
        return value

    def repair(self, partial_strings: bool = False) -> Repair:
        """What can be trusted after the stream stopped early."""
        incomplete = [f.path for f in self.stack]
        partial = None
        if self._mode in (_M_STRING, _M_NUMBER, _M_LITERAL) and (self.stack or not self.done):
            if self._mode == _M_STRING and self._is_key:
                partial = (self.stack[-1].path, "key", self._partial_text())
            else:
                kind = {_M_STRING: STRING, _M_NUMBER: NUMBER}.get(self._mode)
                if kind is None:
                    kind = LITERALS[self._lit[0]][2]
                text = self._partial_text() if self._mode == _M_STRING else "".join(self._buf)
                partial = (self.current_path(), kind, text)
                incomplete.append(self.current_path())
        return Repair(self.snapshot(partial_strings=partial_strings), incomplete, partial)

    # ------------------------------------------------------------- internals
    def _fail(self, msg: str):
        raise JSONSyntaxError(msg, self.offset)

    def _emit(self, name, *args):
        for lst in self.listeners:
            getattr(lst, name)(*args)

    def _partial_text(self) -> str:
        return "".join(self._buf)

    def _step(self, ch: str) -> None:
        mode = self._mode
        if mode == _M_STRING:
            self._string_char(ch)
        elif mode == _M_NUMBER:
            self._number_char(ch)
        elif mode == _M_LITERAL:
            word = self._lit
            if ch != word[self._litpos]:
                self._fail(f"invalid literal (expected {word!r})")
            self._litpos += 1
            if self._litpos == len(word):
                self._mode = _M_STRUCT
                _, val, kind = LITERALS[word[0]]
                self._complete(kind, val)
        else:
            self._struct_char(ch)

    def _struct_char(self, ch: str) -> None:
        if ch in WS:
            return
        if not self.stack:
            if self.done:
                self._fail("extra data after the JSON value")
            self._start_value(ch)
            return
        f = self.stack[-1]
        st = f.state
        if st == _O_AFTER:
            if ch == ",":
                f.state = _O_KEY
            elif ch == "}":
                self._close()
            else:
                self._fail("expected ',' or '}'")
        elif st == _A_AFTER:
            if ch == ",":
                f.state = _A_VALUE
            elif ch == "]":
                self._close()
            else:
                self._fail("expected ',' or ']'")
        elif st == _O_KEY_OR_END or st == _O_KEY:
            if ch == '"':
                self._begin_string(is_key=True)
            elif ch == "}" and st == _O_KEY_OR_END:
                self._close()
            else:
                self._fail("expected a double-quoted key" + (" (trailing comma?)" if ch == "}" else ""))
        elif st == _O_COLON:
            if ch == ":":
                f.state = _O_VALUE
            else:
                self._fail("expected ':'")
        elif st == _O_VALUE:
            self._start_value(ch)
        elif st == _A_VALUE_OR_END:
            if ch == "]":
                self._close()
            else:
                self._start_value(ch)
        elif st == _A_VALUE:
            if ch == "]":
                self._fail("expected a value (trailing comma?)")
            self._start_value(ch)

    def _child_path(self) -> Path:
        if not self.stack:
            return ()
        f = self.stack[-1]
        return f.path + ((f.key,) if f.kind == OBJECT else (f.index,))

    def _start_value(self, ch: str) -> None:
        path = self._child_path()
        if ch == "{" or ch == "[":
            kind = OBJECT if ch == "{" else ARRAY
            container: Any = {} if kind == OBJECT else []
            self.started = True
            self._emit("on_start", path, kind, self.offset)
            if self.stack:
                parent = self.stack[-1]
                if parent.kind == OBJECT:
                    parent.container[parent.key] = container
                else:
                    parent.container.append(container)
            else:
                self.root = container
            self.stack.append(_Frame(kind, container, path))
        elif ch == '"':
            self.started = True
            self._emit("on_start", path, STRING, self.offset)
            self._begin_string(is_key=False)
        elif ch == "-" or ch in DIGITS:
            self.started = True
            self._emit("on_start", path, NUMBER, self.offset)
            self._mode = _M_NUMBER
            self._buf = [ch]
            self._nstate = _N_SIGN if ch == "-" else (_N_ZERO if ch == "0" else _N_INT)
        elif ch in LITERALS:
            word, _, kind = LITERALS[ch]
            self.started = True
            self._emit("on_start", path, kind, self.offset)
            self._mode = _M_LITERAL
            self._lit = word
            self._litpos = 1
            self._buf = [ch]
        else:
            self._fail(f"unexpected character {ch!r} where a value was expected")

    def _begin_string(self, is_key: bool) -> None:
        self._mode = _M_STRING
        self._is_key = is_key
        self._buf = []
        self._esc = 0
        self._hex = ""
        self._high = None

    def _string_char(self, ch: str) -> None:
        esc = self._esc
        if esc == 0:
            if ch == '"':
                self._flush_high()
                self._end_string()
            elif ch == "\\":
                self._esc = 1
            elif ch < " ":
                self._fail("unescaped control character in string")
            else:
                self._flush_high()
                self._out(ch)
        elif esc == 1:
            if ch == "u":
                self._esc = 2
                self._hex = ""
            elif ch in ESCAPES:
                self._flush_high()
                self._esc = 0
                self._out(ESCAPES[ch])
            else:
                self._fail(f"invalid escape \\{ch}")
        else:
            if ch not in HEX:
                self._fail("invalid \\u escape")
            self._hex += ch
            if len(self._hex) == 4:
                self._esc = 0
                code = int(self._hex, 16)
                if self._high is not None:
                    if 0xDC00 <= code <= 0xDFFF:
                        c = 0x10000 + ((self._high - 0xD800) << 10) + (code - 0xDC00)
                        self._high = None
                        self._out(chr(c))
                        return
                    self._flush_high()
                if 0xD800 <= code <= 0xDBFF:
                    self._high = code  # wait: a low surrogate may follow
                else:
                    self._out(chr(code))

    def _flush_high(self) -> None:
        if self._high is not None:
            c = self._high
            self._high = None
            self._out(chr(c))

    def _out(self, c: str) -> None:
        self._buf.append(c)
        f = self.stack[-1] if self.stack else None
        if self._is_key:
            self._emit("on_key_delta", f.path, c, self.offset)
        else:
            self._emit("on_string_delta", self._child_path(), c, self.offset)

    def _end_string(self) -> None:
        text = "".join(self._buf)
        self._mode = _M_STRUCT
        if self._is_key:
            f = self.stack[-1]
            if self.reject_duplicate_keys and text in f.keys:
                self._fail(f"duplicate key {text!r}")
            f.keys.add(text)
            f.key = text
            f.state = _O_COLON
            self._is_key = False
            self._emit("on_key", f.path, text, self.offset)
        else:
            self._complete(STRING, text)

    def _number_char(self, ch: str) -> None:
        s = self._nstate
        nxt = None
        if ch in DIGITS:
            nxt = {_N_SIGN: (_N_ZERO if ch == "0" else _N_INT), _N_INT: _N_INT, _N_DOT: _N_FRAC,
                   _N_FRAC: _N_FRAC, _N_E: _N_EXP, _N_ESIGN: _N_EXP, _N_EXP: _N_EXP}.get(s)
        elif ch == ".":
            nxt = _N_DOT if s in (_N_ZERO, _N_INT) else None
        elif ch in "eE":
            nxt = _N_E if s in (_N_ZERO, _N_INT, _N_FRAC) else None
        elif ch in "+-":
            nxt = _N_ESIGN if s == _N_E else None
        if nxt is not None:
            self._nstate = nxt
            self._buf.append(ch)
            return
        if s not in _N_ACCEPT:
            self._fail("malformed number")
        self._end_number()
        self._step(ch)  # the delimiter belongs to the enclosing structure

    def _end_number(self) -> None:
        text = "".join(self._buf)
        self._mode = _M_STRUCT
        if "." in text or "e" in text or "E" in text:
            val: Any = float(text)
        else:
            val = int(text)
        self._complete(NUMBER, val)

    def _complete(self, kind: str, value: Any) -> None:
        path = self._child_path()
        if self.stack:
            f = self.stack[-1]
            if f.kind == OBJECT:
                f.container[f.key] = value
                f.state = _O_AFTER
            else:
                f.container.append(value)
                f.index += 1
                f.state = _A_AFTER
        else:
            self.root = value
            self.done = True
        self._emit("on_value", path, kind, value, self.offset)

    def _close(self) -> None:
        f = self.stack.pop()
        if self.stack:
            p = self.stack[-1]
            if p.kind == OBJECT:
                p.state = _O_AFTER
            else:
                p.index += 1
                p.state = _A_AFTER
        else:
            self.done = True
        self._emit("on_value", f.path, f.kind, f.container, self.offset)


def parse(text: str, chunks: Iterable[str] | None = None) -> Any:
    """Convenience: parse a whole string (optionally pre-chunked)."""
    p = IncrementalParser()
    for c in (chunks if chunks is not None else [text]):
        p.feed(c)
    return p.finish()
