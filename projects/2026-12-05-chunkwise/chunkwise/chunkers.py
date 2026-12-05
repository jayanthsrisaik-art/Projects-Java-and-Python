"""Chunking strategies. Every chunk keeps the source spans it covers.

Sizes are measured in whitespace-separated words ("tokens" below). That is an approximation of
model tokens, but it is applied identically to every strategy, which is what the comparison needs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .mdparse import Unit, heading_path_at, parse

WORD_RE = re.compile(r"\S+")


def count_tokens(text: str) -> int:
    return len(text.split())


@dataclass
class Chunk:
    doc_id: str
    index: int
    spans: list[tuple[int, int]]  # half-open source ranges, in document order
    body: str  # source text of the spans (joined with newlines)
    prefix: str = ""  # heading breadcrumb, not part of the source spans
    meta: dict = field(default_factory=dict)

    @property
    def chunk_id(self) -> str:
        return f"{self.doc_id}#{self.index}"

    @property
    def text(self) -> str:
        """What gets indexed and what a reader model would see."""
        return f"{self.prefix}\n{self.body}" if self.prefix else self.body

    @property
    def n_tokens(self) -> int:
        return count_tokens(self.text)

    def contains(self, start: int, end: int) -> bool:
        return any(s <= start and end <= e for s, e in self.spans)


@dataclass(frozen=True)
class ChunkerConfig:
    method: str  # fixed | recursive | structure
    size: int = 128  # max tokens per chunk body
    overlap: int = 0  # fixed only
    breadcrumbs: bool = False

    @property
    def name(self) -> str:
        base = self.method
        if self.method == "fixed" and self.overlap:
            base = "fixed+overlap"
        return base + ("+crumbs" if self.breadcrumbs else "")

    def describe(self) -> str:
        extra = f", overlap={self.overlap}" if self.overlap else ""
        return f"{self.name} (size={self.size}{extra})"


def _word_spans(doc: str, start: int = 0, end: int | None = None) -> list[tuple[int, int]]:
    end = len(doc) if end is None else end
    return [(m.start() + start, m.end() + start) for m in WORD_RE.finditer(doc[start:end])]


def _windows(words: list[tuple[int, int]], size: int, overlap: int) -> list[tuple[int, int]]:
    if not words:
        return []
    if size <= 0:
        raise ValueError("size must be positive")
    if not 0 <= overlap < size:
        raise ValueError("overlap must be in [0, size)")
    step = size - overlap
    out = []
    i = 0
    while True:
        j = min(i + size, len(words))
        out.append((words[i][0], words[j - 1][1]))
        if j == len(words):
            break
        i += step
    return out


def chunk_fixed(doc: str, size: int, overlap: int = 0) -> list[list[tuple[int, int]]]:
    """Sliding window of ``size`` words, ignoring document structure."""
    return [[span] for span in _windows(_word_spans(doc), size, overlap)]


_SEPARATORS = ["\n\n", "\n", ". "]


def _split_on(doc: str, s: int, e: int, sep: str) -> list[tuple[int, int]]:
    pieces = []
    pos = s
    while pos < e:
        k = doc.find(sep, pos, e)
        cut = e if k == -1 else k + (len(sep) if sep == ". " else 0)
        piece = (pos, cut)
        if doc[piece[0]:piece[1]].strip():
            # trim surrounding whitespace so spans start/end on text
            a, b = piece
            while a < b and doc[a].isspace():
                a += 1
            while b > a and doc[b - 1].isspace():
                b -= 1
            pieces.append((a, b))
        if k == -1:
            break
        pos = k + len(sep)
    return pieces


def chunk_recursive(doc: str, size: int) -> list[list[tuple[int, int]]]:
    """LangChain-style recursive splitter: paragraphs, then lines, then sentences, then words,
    with adjacent pieces merged greedily up to ``size`` words."""

    def rec(s: int, e: int, level: int) -> list[tuple[int, int]]:
        if count_tokens(doc[s:e]) <= size:
            return [(s, e)]
        if level >= len(_SEPARATORS):
            return _windows(_word_spans(doc, s, e), size, 0)
        out: list[tuple[int, int]] = []
        for a, b in _split_on(doc, s, e, _SEPARATORS[level]):
            out.extend(rec(a, b, level + 1))
        return out

    pieces = rec(0, len(doc), 0)
    chunks: list[list[tuple[int, int]]] = []
    cur: tuple[int, int] | None = None
    cur_tokens = 0
    for a, b in pieces:
        t = count_tokens(doc[a:b])
        if cur is not None and cur_tokens + t <= size:
            cur = (cur[0], b)
            cur_tokens += t
        else:
            if cur is not None:
                chunks.append([cur])
            cur, cur_tokens = (a, b), t
    if cur is not None:
        chunks.append([cur])
    return chunks


def _split_unit(doc: str, u: Unit, size: int) -> list[Unit]:
    """Split an oversized unit at line boundaries, falling back to word windows."""
    if count_tokens(u.text(doc)) <= size:
        return [u]
    parts: list[Unit] = []
    for a, b in _split_on(doc, u.start, u.end, "\n"):
        if count_tokens(doc[a:b]) <= size:
            parts.append(Unit(u.kind, a, b, u.path, u.table_id, u.level))
        else:
            for wa, wb in _windows(_word_spans(doc, a, b), size, 0):
                parts.append(Unit(u.kind, wa, wb, u.path, u.table_id, u.level))
    # re-merge consecutive lines (e.g. code) up to size so we do not over-fragment
    merged: list[Unit] = []
    for p in parts:
        if merged and count_tokens(doc[merged[-1].start:p.end]) <= size:
            last = merged[-1]
            merged[-1] = Unit(last.kind, last.start, p.end, last.path, last.table_id, last.level)
        else:
            merged.append(p)
    return merged


def chunk_structure(doc: str, size: int, units: list[Unit] | None = None) -> list[tuple[list[tuple[int, int]], tuple[str, ...]]]:
    """Section-bounded packing of whole blocks.

    * never crosses a heading boundary (each chunk belongs to exactly one section);
    * never splits a table row, list item or (small enough) code block;
    * when a table continues into a new chunk, the table header is repeated in that chunk.
    Returns (spans, section path) per chunk.
    """
    units = parse(doc) if units is None else units
    headers = {u.table_id: u for u in units if u.kind == "table_header"}
    out: list[tuple[list[tuple[int, int]], tuple[str, ...]]] = []

    cur: list[Unit] = []
    cur_header: Unit | None = None
    cur_tokens = 0

    def flush() -> None:
        nonlocal cur, cur_header, cur_tokens
        if cur:
            spans = []
            if cur_header is not None:
                spans.append((cur_header.start, cur_header.end))
            spans.append((cur[0].start, cur[-1].end))
            out.append((spans, cur[0].path))
        cur, cur_header, cur_tokens = [], None, 0

    for unit in units:
        for u in _split_unit(doc, unit, size):
            t = count_tokens(u.text(doc))
            same_section = bool(cur) and cur[0].path == u.path
            if not same_section or cur_tokens + t > size:
                flush()
            if not cur and u.kind == "table_row":
                h = headers[u.table_id]
                ht = count_tokens(h.text(doc))
                if ht + t <= size:
                    cur_header, cur_tokens = h, ht
            cur.append(u)
            cur_tokens += t
    flush()
    return out


def build_chunks(doc_id: str, doc: str, cfg: ChunkerConfig) -> list[Chunk]:
    units = parse(doc)
    if cfg.method == "fixed":
        raw = [(spans, None) for spans in chunk_fixed(doc, cfg.size, cfg.overlap)]
    elif cfg.method == "recursive":
        raw = [(spans, None) for spans in chunk_recursive(doc, cfg.size)]
    elif cfg.method == "structure":
        raw = chunk_structure(doc, cfg.size, units)
    else:
        raise ValueError(f"unknown chunking method: {cfg.method}")

    chunks = []
    for i, (spans, path) in enumerate(raw):
        body = "\n".join(doc[s:e] for s, e in spans)
        prefix = ""
        if cfg.breadcrumbs:
            p = path if path is not None else heading_path_at(units, spans[0][0])
            prefix = " > ".join(p)
        chunks.append(Chunk(doc_id, i, spans, body, prefix))
    return chunks
