from payband.evaluate import run_seed, summarize, to_markdown


def test_benchmark_runs_end_to_end_on_small_seed():
    r = run_seed(seed=97, n_jobs=600)
    assert r["parse"]["payband"]["exact_field_accuracy"] > r["parse"]["naive"]["exact_field_accuracy"]
    assert r["dedupe"]["containment_0.8_best_match (payband)"]["f1"] > r["dedupe"]["exact_company_title_location"]["f1"]
    assert r["leak_check_job_split"]["test_jobs_whose_true_job_is_in_train"] <= 2
    js = r["job_split"]
    assert js["ridge"]["mdape"] < js["global_median"]["mdape"]
    lk = r["posting_split_leaky"]
    assert lk["share_of_test_postings_with_twin_in_train"] > 0.3
    md = to_markdown(summarize([r]), [97], 1.0)
    assert "Leaky posting-level split" in md
