"""Minimal Markdown block parser that keeps exact character offsets.

The parser only recognises what chunking needs: ATX headings, fenced code blocks, pipe tables,
list items and paragraphs. Every unit records the half-open span ``[start, end)`` of the source
text it came from and the heading path in force at that point, so chunks built from units can
always be mapped back to the original document.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
FENCE_RE = re.compile(r"^(```|~~~)")
LIST_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")


@dataclass
class Unit:
    """An atomic piece of a document that a structure-aware chunker never splits."""

    kind: str  # heading | paragraph | list_item | table_header | table_row | code
    start: int
    end: int
    path: tuple[str, ...]  # heading texts from H1 down to the enclosing heading
    table_id: int | None = None
    level: int = 0  # heading level for kind == "heading"

    def text(self, doc: str) -> str:
        return doc[self.start:self.end]


@dataclass
class Line:
    start: int
    end: int  # excludes the newline
    text: str


def _lines(doc: str) -> list[Line]:
    out: list[Line] = []
    pos = 0
    for raw in doc.splitlines(keepends=True):
        body = raw.rstrip("\r\n")
        out.append(Line(pos, pos + len(body), body))
        pos += len(raw)
    return out


def _is_table_line(text: str) -> bool:
    s = text.strip()
    return s.startswith("|") and s.count("|") >= 2


@dataclass
class _State:
    path: list[tuple[int, str]] = field(default_factory=list)

    def push(self, level: int, title: str) -> None:
        while self.path and self.path[-1][0] >= level:
            self.path.pop()
        self.path.append((level, title))

    def titles(self) -> tuple[str, ...]:
        return tuple(t for _, t in self.path)


def parse(doc: str) -> list[Unit]:
    """Split ``doc`` into units in document order."""
    lines = _lines(doc)
    units: list[Unit] = []
    state = _State()
    table_counter = 0
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        text = line.text
        if not text.strip():
            i += 1
            continue
        m = HEADING_RE.match(text)
        if m:
            level = len(m.group(1))
            state.push(level, m.group(2).strip())
            units.append(Unit("heading", line.start, line.end, state.titles(), level=level))
            i += 1
            continue
        fm = FENCE_RE.match(text.lstrip())
        if fm:
            fence = fm.group(1)
            j = i + 1
            while j < n and not lines[j].text.lstrip().startswith(fence):
                j += 1
            last = lines[min(j, n - 1)]
            units.append(Unit("code", line.start, last.end, state.titles()))
            i = j + 1
            continue
        if _is_table_line(text) and i + 1 < n and TABLE_SEP_RE.match(lines[i + 1].text):
            table_counter += 1
            tid = table_counter
            units.append(Unit("table_header", line.start, lines[i + 1].end, state.titles(), tid))
            j = i + 2
            while j < n and _is_table_line(lines[j].text):
                units.append(Unit("table_row", lines[j].start, lines[j].end, state.titles(), tid))
                j += 1
            i = j
            continue
        if LIST_RE.match(text):
            j = i + 1
            # continuation lines: indented, non-blank, not a new item
            while (
                j < n
                and lines[j].text.strip()
                and not LIST_RE.match(lines[j].text)
                and lines[j].text.startswith((" ", "\t"))
            ):
                j += 1
            units.append(Unit("list_item", line.start, lines[j - 1].end, state.titles()))
            i = j
            continue
        # paragraph: consecutive non-blank lines that start no other block
        j = i + 1
        while j < n:
            t = lines[j].text
            if (
                not t.strip()
                or HEADING_RE.match(t)
                or FENCE_RE.match(t.lstrip())
                or LIST_RE.match(t)
                or _is_table_line(t)
            ):
                break
            j += 1
        units.append(Unit("paragraph", line.start, lines[j - 1].end, state.titles()))
        i = j
    return units


def heading_path_at(units: list[Unit], offset: int) -> tuple[str, ...]:
    """Heading path in force at character ``offset`` (path of the last unit starting at or before it)."""
    path: tuple[str, ...] = ()
    for u in units:
        if u.start > offset:
            break
        path = u.path
    return path
