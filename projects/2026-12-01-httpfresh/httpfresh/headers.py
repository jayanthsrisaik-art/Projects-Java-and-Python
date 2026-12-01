"""HTTP header helpers: a case-insensitive multi-map, Cache-Control parsing,
HTTP-date handling and entity-tag comparison.

Everything here is pure and stdlib-only so the cache core can be tested
without any HTTP client library.
"""
from __future__ import annotations

import email.utils
import re
from dataclasses import dataclass
from typing import Iterable, Iterator

# Hop-by-hop fields are never stored (RFC 9111 §3.1, RFC 9110 §7.6.1).
HOP_BY_HOP = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-connection",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)


class Headers:
    """Ordered, case-insensitive multi-valued header map."""

    def __init__(self, items: Iterable[tuple[str, str]] | dict[str, str] | None = None):
        self._items: list[tuple[str, str]] = []
        if items is None:
            return
        if isinstance(items, dict):
            items = items.items()
        for name, value in items:
            self._items.append((str(name), str(value)))

    # -- reading -----------------------------------------------------------
    def get(self, name: str, default: str | None = None) -> str | None:
        """All values for ``name`` joined with ", " (RFC 9110 §5.3)."""
        values = self.get_all(name)
        if not values:
            return default
        return ", ".join(values)

    def get_all(self, name: str) -> list[str]:
        lname = name.lower()
        return [v for n, v in self._items if n.lower() == lname]

    def __contains__(self, name: object) -> bool:
        return isinstance(name, str) and any(n.lower() == name.lower() for n, _ in self._items)

    def items(self) -> list[tuple[str, str]]:
        return list(self._items)

    def __iter__(self) -> Iterator[tuple[str, str]]:
        return iter(list(self._items))

    def __len__(self) -> int:
        return len(self._items)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Headers):
            return NotImplemented
        norm = lambda h: [(n.lower(), v) for n, v in h._items]  # noqa: E731
        return norm(self) == norm(other)

    def __repr__(self) -> str:
        return f"Headers({self._items!r})"

    # -- writing -----------------------------------------------------------
    def set(self, name: str, value: str) -> None:
        """Replace every value of ``name`` with a single value, keeping position."""
        lname = name.lower()
        out: list[tuple[str, str]] = []
        placed = False
        for n, v in self._items:
            if n.lower() == lname:
                if not placed:
                    out.append((name, value))
                    placed = True
            else:
                out.append((n, v))
        if not placed:
            out.append((name, value))
        self._items = out

    def add(self, name: str, value: str) -> None:
        self._items.append((name, value))

    def remove(self, name: str) -> None:
        lname = name.lower()
        self._items = [(n, v) for n, v in self._items if n.lower() != lname]

    def copy(self) -> "Headers":
        return Headers(self._items)

    def without_hop_by_hop(self) -> "Headers":
        """Drop hop-by-hop fields plus any field named in ``Connection``."""
        extra = {t.strip().lower() for t in split_list(self.get("connection", "") or "")}
        drop = HOP_BY_HOP | extra
        return Headers([(n, v) for n, v in self._items if n.lower() not in drop])


# ---------------------------------------------------------------------------
# list / directive parsing
# ---------------------------------------------------------------------------

def split_list(value: str) -> list[str]:
    """Split a comma-separated field value, respecting quoted strings."""
    parts: list[str] = []
    buf: list[str] = []
    in_quotes = False
    escape = False
    for ch in value:
        if escape:
            buf.append(ch)
            escape = False
            continue
        if in_quotes and ch == "\\":
            buf.append(ch)
            escape = True
            continue
        if ch == '"':
            in_quotes = not in_quotes
            buf.append(ch)
            continue
        if ch == "," and not in_quotes:
            part = "".join(buf).strip()
            if part:
                parts.append(part)
            buf = []
            continue
        buf.append(ch)
    part = "".join(buf).strip()
    if part:
        parts.append(part)
    return parts


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        return re.sub(r"\\(.)", r"\1", value[1:-1])
    return value


@dataclass(frozen=True)
class CacheControl:
    """Parsed Cache-Control directives.

    ``directives`` maps lower-cased directive names to their argument (or
    ``None`` when the directive has no argument). If a directive appears more
    than once the first occurrence wins, except that duplicated *delta-second*
    directives with conflicting values are treated as invalid (``invalid``
    contains their names) - RFC 9111 §4.2.1 says such a response should be
    considered stale.
    """

    directives: dict[str, str | None]
    invalid: frozenset[str] = frozenset()

    def has(self, name: str) -> bool:
        return name in self.directives

    def seconds(self, name: str) -> int | None:
        """Delta-seconds argument of ``name``; None if absent or malformed."""
        if name not in self.directives or name in self.invalid:
            return None
        return parse_delta_seconds(self.directives[name])


_DELTA_DIRECTIVES = {"max-age", "s-maxage", "max-stale", "min-fresh", "stale-while-revalidate", "stale-if-error"}


def parse_cache_control(value: str | None) -> CacheControl:
    directives: dict[str, str | None] = {}
    invalid: set[str] = set()
    if not value:
        return CacheControl({})
    for part in split_list(value):
        if "=" in part:
            name, _, arg = part.partition("=")
            name = name.strip().lower()
            arg_v: str | None = _unquote(arg)
        else:
            name, arg_v = part.strip().lower(), None
        if not name:
            continue
        if name in directives:
            if name in _DELTA_DIRECTIVES and directives[name] != arg_v:
                invalid.add(name)
            continue
        directives[name] = arg_v
    return CacheControl(directives, frozenset(invalid))


def parse_delta_seconds(arg: str | None) -> int | None:
    """RFC 9111 §1.2.2 delta-seconds; huge values saturate at 2**31."""
    if arg is None:
        return None
    arg = arg.strip()
    if not arg.isdigit():
        return None
    return min(int(arg), 2**31)


# ---------------------------------------------------------------------------
# dates
# ---------------------------------------------------------------------------

def parse_http_date(value: str | None) -> float | None:
    """Parse an HTTP-date (IMF-fixdate, RFC 850 or asctime). None if invalid."""
    if not value:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(value.strip())
    except (TypeError, ValueError, IndexError):
        return None
    if dt is None:
        return None
    if dt.tzinfo is None:  # asctime / RFC 850 forms are implicitly GMT
        import datetime as _dt

        dt = dt.replace(tzinfo=_dt.timezone.utc)
    return dt.timestamp()


def format_http_date(ts: float) -> str:
    return email.utils.formatdate(ts, usegmt=True)


# ---------------------------------------------------------------------------
# entity tags
# ---------------------------------------------------------------------------

_ETAG_RE = re.compile(r'\s*(W/)?("(?:[^"\\]|\\.)*")\s*')


@dataclass(frozen=True)
class ETag:
    opaque: str  # including quotes
    weak: bool

    def __str__(self) -> str:
        return ("W/" if self.weak else "") + self.opaque


def parse_etag(value: str | None) -> ETag | None:
    if not value:
        return None
    m = _ETAG_RE.fullmatch(value)
    if not m:
        return None
    return ETag(m.group(2), bool(m.group(1)))


def parse_etag_list(value: str | None) -> list[ETag] | str:
    """Parse If-None-Match; returns "*" for the wildcard."""
    if value is None:
        return []
    if value.strip() == "*":
        return "*"
    tags = [parse_etag(p) for p in split_list(value)]
    return [t for t in tags if t is not None]


def weak_match(a: ETag, b: ETag) -> bool:
    """Weak comparison (RFC 9110 §8.8.3.2): opaque tags equal."""
    return a.opaque == b.opaque


def strong_match(a: ETag, b: ETag) -> bool:
    return not a.weak and not b.weak and a.opaque == b.opaque


def normalize_field_value(value: str | None) -> str | None:
    """Normalise a header value for Vary matching (RFC 9111 §4.1):
    collapse whitespace and re-join list members with ", "."""
    if value is None:
        return None
    members = [re.sub(r"\s+", " ", m) for m in split_list(value)]
    return ", ".join(members)
