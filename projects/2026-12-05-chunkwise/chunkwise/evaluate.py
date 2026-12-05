"""Retrieval + reader evaluation of chunking strategies at equal context-token budgets."""

from __future__ import annotations

import statistics
from dataclasses import dataclass

from .bm25 import BM25
from .chunkers import Chunk, ChunkerConfig, build_chunks
from .corpus import Question
from .reader import read

BUDGETS = (200, 400, 800)
RECALL_KS = (1, 3, 5)
SEARCH_DEPTH = 100


class Index:
    def __init__(self, docs: dict[str, str], cfg: ChunkerConfig):
        self.docs = docs
        self.cfg = cfg
        self.chunks: list[Chunk] = []
        for doc_id in sorted(docs):
            self.chunks.extend(build_chunks(doc_id, docs[doc_id], cfg))
        self.bm25 = BM25([c.text for c in self.chunks])

    def search(self, query: str, k: int = SEARCH_DEPTH) -> list[Chunk]:
        return [self.chunks[i] for i, _ in self.bm25.rank(query, k)]

    def pack(self, ranked: list[Chunk], budget: int) -> list[Chunk]:
        """Greedy in rank order; a chunk that does not fit is skipped and packing continues."""
        out, used = [], 0
        for c in ranked:
            if used + c.n_tokens <= budget:
                out.append(c)
                used += c.n_tokens
        return out


def _hit(chunks: list[Chunk], q: Question) -> Chunk | None:
    for c in chunks:
        if c.doc_id == q.doc_id and c.contains(q.evidence_start, q.evidence_end):
            return c
    return None


def _self_contained(c: Chunk, q: Question) -> bool:
    low = c.text.lower()
    return all(m.lower() in low for m in q.must_mention)


@dataclass
class QuestionResult:
    qid: str
    kind: str
    first_rank: int | None  # 1-based rank of the first chunk containing the evidence
    hit_at_budget: dict[int, bool]
    contextual_at_budget: dict[int, bool]
    reader_correct_at_budget: dict[int, bool]
    tokens_at_budget: dict[int, int]


def evaluate_question(index: Index, q: Question, budgets=BUDGETS) -> QuestionResult:
    ranked = index.search(q.question)
    first_rank = None
    for r, c in enumerate(ranked, 1):
        if c.doc_id == q.doc_id and c.contains(q.evidence_start, q.evidence_end):
            first_rank = r
            break
    hit, ctx, reader_ok, toks = {}, {}, {}, {}
    for b in budgets:
        packed = index.pack(ranked, b)
        h = _hit(packed, q)
        hit[b] = h is not None
        ctx[b] = h is not None and _self_contained(h, q)
        ans = read(q.question, packed, index.docs)
        reader_ok[b] = (
            ans is not None
            and ans.chunk.doc_id == q.doc_id
            and ans.start < q.evidence_end
            and q.evidence_start < ans.end
            and q.answer.lower() in ans.text.lower()
        )
        toks[b] = sum(c.n_tokens for c in packed)
    return QuestionResult(q.qid, q.kind, first_rank, hit, ctx, reader_ok, toks)


def summarize(index: Index, results: list[QuestionResult], budgets=BUDGETS) -> dict:
    n = len(results)
    sizes = [c.n_tokens for c in index.chunks]
    row = {
        "chunker": index.cfg.describe(),
        "name": index.cfg.name,
        "size": index.cfg.size,
        "overlap": index.cfg.overlap,
        "n_chunks": len(index.chunks),
        "mean_chunk_tokens": round(statistics.mean(sizes), 1),
        "n_questions": n,
        "recall": {k: round(sum(r.first_rank is not None and r.first_rank <= k for r in results) / n, 3) for k in RECALL_KS},
        "mrr@10": round(sum(1 / r.first_rank for r in results if r.first_rank and r.first_rank <= 10) / n, 3),
        "hit": {b: round(sum(r.hit_at_budget[b] for r in results) / n, 3) for b in budgets},
        "contextual": {b: round(sum(r.contextual_at_budget[b] for r in results) / n, 3) for b in budgets},
        "reader": {b: round(sum(r.reader_correct_at_budget[b] for r in results) / n, 3) for b in budgets},
        "by_kind": {},
    }
    for kind in sorted({r.kind for r in results}):
        rs = [r for r in results if r.kind == kind]
        row["by_kind"][kind] = {
            "n": len(rs),
            "hit@400": round(sum(r.hit_at_budget[400] for r in rs) / len(rs), 3) if 400 in budgets else None,
            "reader@400": round(sum(r.reader_correct_at_budget[400] for r in rs) / len(rs), 3) if 400 in budgets else None,
        }
    return row


def run(docs: dict[str, str], questions: list[Question], cfg: ChunkerConfig, budgets=BUDGETS) -> dict:
    index = Index(docs, cfg)
    results = [evaluate_question(index, q, budgets) for q in questions]
    return summarize(index, results, budgets)


# Strategies compared in the benchmark. Size is tuned on dev for each one.
STRATEGIES = [
    ("fixed", 0, False),
    ("fixed+overlap", 25, False),  # overlap as a percentage of size
    ("recursive", 0, False),
    ("fixed", 0, True),
    ("recursive", 0, True),
    ("structure", 0, False),
    ("structure", 0, True),
]
SIZES = (32, 64, 128, 256)
TUNE_BUDGET = 400


def make_config(method: str, overlap_pct: int, crumbs: bool, size: int) -> ChunkerConfig:
    base = "fixed" if method.startswith("fixed") else method
    return ChunkerConfig(base, size, size * overlap_pct // 100, crumbs)


def benchmark(dev, test, sizes=SIZES, strategies=STRATEGIES, budgets=BUDGETS) -> dict:
    """Pick each strategy's size on dev (by reader accuracy at TUNE_BUDGET), report on test."""
    dev_docs, dev_q = dev
    test_docs, test_q = test
    out = {"tuning": [], "test": []}
    for method, ov, crumbs in strategies:
        best = None
        for size in sizes:
            row = run(dev_docs, dev_q, make_config(method, ov, crumbs, size), budgets)
            out["tuning"].append(row)
            key = (row["reader"][TUNE_BUDGET], row["hit"][TUNE_BUDGET], -size)
            if best is None or key > best[0]:
                best = (key, size)
        cfg = make_config(method, ov, crumbs, best[1])
        out["test"].append(run(test_docs, test_q, cfg, budgets))
    return out
