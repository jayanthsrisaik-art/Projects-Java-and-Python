"""Offline extractive reader: picks one line/sentence from the packed context.

It stands in for an LLM reader in the benchmark so the downstream effect of chunking can be
measured without API access. It only sees what an LLM would see: the packed chunk texts, in
rank order. It is deliberately simple and identical for every chunker.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass

from .bm25 import tokenize
from .chunkers import Chunk

SENT_RE = re.compile(r"[^.\n]+(?:\.(?!\w)|$)")
LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s")
FIRST_ITEM_RE = re.compile(r"^\s*1[.)]\s")
CONTEXT_WEIGHT = 1.0


@dataclass
class Candidate:
    chunk: Chunk
    start: int
    end: int
    text: str


def candidates(chunk: Chunk, doc: str) -> list[Candidate]:
    """Answerable pieces of a chunk: table rows, list items, code lines and sentences."""
    out = []
    for s, e in chunk.spans:
        for line_m in re.finditer(r"[^\n]+", doc[s:e]):
            ls, le = s + line_m.start(), s + line_m.end()
            line = doc[ls:le]
            stripped = line.lstrip()
            if stripped.startswith(("|---", "```", "#", "| Parameter")):
                continue
            if stripped.startswith("|") or LIST_ITEM_RE.match(line) or ". " not in line:
                out.append(Candidate(chunk, ls, le, line.strip()))
                continue
            for m in SENT_RE.finditer(line):
                if m.group().strip():
                    out.append(Candidate(chunk, ls + m.start(), ls + m.end(), m.group().strip()))
    return out


def _is_identifier(t: str) -> bool:
    return "_" in t


def read(question: str, packed: list[Chunk], docs: dict[str, str]) -> Candidate | None:
    """Pick the candidate maximising

        sum of in-context IDF of query terms the line contains
        + CONTEXT_WEIGHT x number of query terms in the line's whole chunk text.

    In-context IDF stops words that every packed line repeats (the component name) from
    outweighing the one specific term (`timeout_ms`). The chunk term is how heading context
    helps: two identical `timeout_ms` rows can only be told apart if the text around the row
    names the product/component. "first" in the question matches a list item numbered 1 (worth two rare terms).
    Lines containing more of the question's identifiers (`snake_case` names) always win: an
    exact configuration key is the strongest signal a technical question carries.
    """
    q = set(tokenize(question))
    first = "first" in q
    cands: list[tuple[int, Candidate, set[str], int]] = []
    for rank, ch in enumerate(packed):
        ctx = len(q & set(tokenize(ch.text)))
        for cand in candidates(ch, docs[ch.doc_id]):
            cands.append((rank, cand, set(tokenize(cand.text)), ctx))
    if not cands:
        return None
    n = len(cands)
    df = {t: sum(t in toks for _, _, toks, _ in cands) for t in q}
    idf = {t: math.log(1 + n / df[t]) if df[t] else 0.0 for t in q}
    idents = {t for t in q if _is_identifier(t)}
    best = None
    for rank, cand, toks, ctx in cands:
        score = sum(idf[t] for t in q & toks) + CONTEXT_WEIGHT * ctx
        if first and FIRST_ITEM_RE.match(cand.text):
            score += 2 * math.log(1 + n)  # a numbered item 1 answers both "first" and "step"
        key = (len(idents & toks), round(score, 9), -rank, -cand.start)
        if best is None or key > best[0]:
            best = (key, cand)
    return best[1]
