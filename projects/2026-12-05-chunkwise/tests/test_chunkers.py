import re

import pytest

from chunkwise.chunkers import (
    ChunkerConfig,
    build_chunks,
    chunk_fixed,
    chunk_recursive,
    chunk_structure,
    count_tokens,
)
from chunkwise.corpus import make_corpus
from chunkwise.mdparse import parse

DOCS, QUESTIONS = make_corpus("dev", 1, n_docs=2)
DOC = DOCS["orion"]

CONFIGS = [
    ChunkerConfig("fixed", 64),
    ChunkerConfig("fixed", 64, 16),
    ChunkerConfig("recursive", 64),
    ChunkerConfig("structure", 64),
    ChunkerConfig("structure", 200, 0, True),
    ChunkerConfig("fixed", 32, 0, True),
]


@pytest.mark.parametrize("cfg", CONFIGS, ids=lambda c: c.describe())
def test_every_word_is_covered_and_spans_are_source_text(cfg):
    chunks = build_chunks("orion", DOC, cfg)
    for m in re.finditer(r"\S+", DOC):
        assert any(c.contains(m.start(), m.end()) for c in chunks), m.group()
    for c in chunks:
        assert c.body == "\n".join(DOC[s:e] for s, e in c.spans)
        if cfg.breadcrumbs:
            assert c.text.startswith(c.prefix + "\n") and c.prefix.startswith("Orion Operations Guide")


@pytest.mark.parametrize("cfg", CONFIGS, ids=lambda c: c.describe())
def test_size_limit_respected(cfg):
    for c in build_chunks("orion", DOC, cfg):
        assert count_tokens(c.body) <= cfg.size


def test_fixed_windows_and_overlap():
    doc = " ".join(f"w{i}" for i in range(10))
    spans = [s[0] for s in chunk_fixed(doc, 4)]
    assert [doc[a:b] for a, b in spans] == ["w0 w1 w2 w3", "w4 w5 w6 w7", "w8 w9"]
    spans = [s[0] for s in chunk_fixed(doc, 4, 2)]
    assert [doc[a:b] for a, b in spans] == ["w0 w1 w2 w3", "w2 w3 w4 w5", "w4 w5 w6 w7", "w6 w7 w8 w9"]
    with pytest.raises(ValueError):
        chunk_fixed(doc, 4, 4)


def test_recursive_prefers_paragraph_boundaries():
    doc = "alpha beta gamma.\n\ndelta epsilon.\n\nzeta eta theta iota."
    chunks = chunk_recursive(doc, 5)
    texts = [doc[s[0][0]:s[0][1]] for s in chunks]
    assert texts == ["alpha beta gamma.\n\ndelta epsilon.", "zeta eta theta iota."]


def test_structure_never_splits_rows_and_repeats_table_header():
    units = parse(DOC)
    rows = [u for u in units if u.kind == "table_row"]
    chunks = chunk_structure(DOC, 40, units)
    for r in rows:
        assert any(any(s <= r.start and r.end <= e for s, e in spans) for spans, _ in chunks)
    continued = [spans for spans, _ in chunks if len(spans) == 2]
    assert continued, "a 40-word limit must force at least one table to continue"
    for spans in continued:
        assert DOC[spans[0][0]:spans[0][1]].startswith("| Parameter | Default | Notes |")


def test_structure_chunks_stay_inside_one_section():
    units = parse(DOC)
    for spans, path in chunk_structure(DOC, 400, units):
        inside = [u for u in units if any(s <= u.start and u.end <= e for s, e in spans)]
        assert {u.path for u in inside if u.kind != "table_header"} == {path}


def test_unknown_method():
    with pytest.raises(ValueError):
        build_chunks("x", DOC, ChunkerConfig("semantic", 64))
