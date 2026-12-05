from chunkwise.corpus import PRODUCTS_DEV, PRODUCTS_TEST, load_corpus, make_corpus, write_corpus


def test_deterministic_and_evidence_spans_contain_answers():
    d1, q1 = make_corpus("dev", 1, n_docs=3)
    d2, q2 = make_corpus("dev", 1, n_docs=3)
    assert d1 == d2 and q1 == q2
    assert len(q1) == 3 * 6 * 5
    for q in q1:
        evidence = d1[q.doc_id][q.evidence_start:q.evidence_end]
        assert q.answer in evidence
        assert all(m.lower() in q.question.lower() for m in q.must_mention)


def test_splits_use_disjoint_products():
    assert not set(PRODUCTS_DEV) & set(PRODUCTS_TEST)
    dev, _ = make_corpus("dev", 1, n_docs=12)
    test, _ = make_corpus("test", 2, n_docs=12)
    assert not set(dev) & set(test)


def test_roundtrip(tmp_path):
    docs, qs = make_corpus("test", 2, n_docs=2)
    write_corpus(tmp_path, docs, qs)
    docs2, qs2 = load_corpus(tmp_path)
    assert docs2 == docs and qs2 == qs
