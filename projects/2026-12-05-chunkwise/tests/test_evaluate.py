from chunkwise.chunkers import ChunkerConfig
from chunkwise.corpus import Question, make_corpus
from chunkwise.evaluate import Index, benchmark, evaluate_question, run

# Two products with identical parameter names: the row alone cannot say which product it is.
TEMPLATE = """# {p} Guide

{filler}

## Cache

| Parameter | Default |
|---|---|
| `timeout_ms` | {v}ms |
"""
FILLER = " ".join(f"word{i}" for i in range(60))
DOCS = {p.lower(): TEMPLATE.format(p=p, v=v, filler=FILLER) for p, v in [("Alpha", 111), ("Beta", 222)]}


def _question(p, v):
    doc = DOCS[p.lower()]
    start = doc.index("| `timeout_ms`")
    end = doc.index("\n", start)
    return Question("q", p.lower(), "table", f"Default timeout_ms of the {p} cache?", f"{v}ms", start, end, [p, "cache"])


def test_breadcrumbs_disambiguate_identical_rows():
    q = _question("Beta", 222)
    plain = Index(DOCS, ChunkerConfig("fixed", 20))
    crumbs = Index(DOCS, ChunkerConfig("structure", 20, 0, True))
    r_plain = evaluate_question(plain, q, budgets=(30,))
    r_crumbs = evaluate_question(crumbs, q, budgets=(30,))
    assert r_crumbs.first_rank == 1
    assert r_crumbs.hit_at_budget[30] and r_crumbs.contextual_at_budget[30]
    assert r_crumbs.reader_correct_at_budget[30]
    assert not r_plain.contextual_at_budget[30]  # the plain chunk never names "Beta"


def test_pack_respects_budget_and_skips_oversized():
    index = Index(DOCS, ChunkerConfig("fixed", 50))
    ranked = index.search("word1 cache")
    for budget in (10, 60, 200):
        packed = index.pack(ranked, budget)
        assert sum(c.n_tokens for c in packed) <= budget
    packed = index.pack(ranked, 60)
    assert packed == [c for c in ranked if c in packed]  # rank order kept
    used = 0
    for c in ranked:  # greedy: a chunk is skipped only if it did not fit at its turn
        if c in packed:
            used += c.n_tokens
        else:
            assert used + c.n_tokens > 60


def test_run_summary_shapes_and_bounds():
    docs, qs = make_corpus("dev", 1, n_docs=2)
    row = run(docs, qs, ChunkerConfig("structure", 128, 0, True))
    assert row["n_questions"] == len(qs)
    for metric in ("hit", "contextual", "reader"):
        for b, v in row[metric].items():
            assert 0 <= v <= 1
    assert row["contextual"][400] <= row["hit"][400]
    assert row["recall"][1] <= row["recall"][3] <= row["recall"][5]


def test_benchmark_tunes_on_dev_only():
    dev = make_corpus("dev", 1, n_docs=2)
    test = make_corpus("test", 2, n_docs=2)
    out = benchmark(dev, test, sizes=(32, 128), strategies=[("fixed", 0, False), ("structure", 0, True)])
    assert len(out["tuning"]) == 4 and len(out["test"]) == 2
    assert all(r["n_questions"] == len(dev[1]) for r in out["tuning"])
    assert all(r["n_questions"] == len(test[1]) for r in out["test"])
    # the size reported on test is the dev winner for that strategy
    for name, test_row in zip(["fixed", "structure+crumbs"], out["test"]):
        dev_rows = [r for r in out["tuning"] if r["name"] == name]
        best = max(dev_rows, key=lambda r: (r["reader"][400], r["hit"][400], -r["size"]))
        assert test_row["size"] == best["size"]
