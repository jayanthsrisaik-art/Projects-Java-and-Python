from chunkwise.bm25 import BM25, tokenize


def test_tokenize_stems_words_but_not_identifiers():
    assert tokenize("Listens on the Defaults") == ["listen", "default"]
    assert tokenize("`idle_timeout_s` is 30s") == ["idle_timeout_s", "30s"]


def test_rank_prefers_rare_matching_terms_and_breaks_ties_by_index():
    bm = BM25(["cache tier timeout_ms", "cache tier pool_size", "unrelated words here", "cache tier pool_size"])
    ranked = bm.rank("pool_size of the cache tier")
    assert [i for i, _ in ranked][:2] == [1, 3]
    assert bm.rank("nothing matches") == []
    assert len(bm.rank("cache", k=2)) == 2
