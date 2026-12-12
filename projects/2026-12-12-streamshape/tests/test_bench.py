"""A small run of the benchmark: the headline properties must hold."""
from eval.bench import bench
from eval.corpus import build, load_schemas
from streamshape.baseline import validate_at_end


def test_corpus_labels_come_from_the_oracle_and_valid_docs_are_valid():
    schemas = load_schemas()
    docs = build(7, 10)
    assert {d["mode"] for d in docs} >= {"valid", "enum_drift", "truncated", "markdown_fence"}
    for d in docs:
        if d["mode"] == "valid":
            assert validate_at_end(schemas[d["schema"]], d["text"])[0] == "valid"
        elif d["mode"] != "truncated":
            assert validate_at_end(schemas[d["schema"]], d["text"])[0] != "valid", d


def test_small_bench():
    res = bench([11], 12)
    for mode, m in res["modes"].items():
        assert m["verdict_agreement"] == 1.0, mode
    assert res["truncation"]["flagged_truncated"] == res["truncation"]["n"]
    assert res["truncation"]["ss_wrong"] == 0
    assert res["premature_values"]["ss_wrong"] == 0
    assert res["modes"]["markdown_fence"]["median_frac_read_at_detection"] < 0.05
