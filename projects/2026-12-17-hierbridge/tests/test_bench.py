"""Small benchmark run: hierbridge must agree with the generator's own ground truth."""
from hierbridge import bench


def test_matches_ground_truth_and_beats_shortcuts(tmp_path):
    res = bench.run_seed(7, tmp_path, n_postings=3000)
    assert res["as_was"]["hierbridge"]["misrouted_postings"] == 0
    assert res["as_is"]["hierbridge"]["misrouted_postings"] == 0
    assert res["rejects_match"], (res["rejects_expected"], res["rejects_got"])
    assert res["shuffle_identical"]
    assert res["as_was"]["current_only"]["misrouted_postings"] > 0
    assert res["as_was"]["month_end_snapshot"]["misrouted_postings"] > 0
    assert res["as_is"]["as_is_no_merges"]["unmapped_postings"] > 0
