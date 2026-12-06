from payband.dedupe import (cluster_postings, containment, exact_key_clusters, norm_company, norm_title,
                            pairwise_scores, shingles)


def P(pid, title, desc, company="Acme Inc", location="Berlin"):
    return {"posting_id": pid, "title": title, "description": desc, "company": company, "location": location}


DESC = ("Acme is hiring a Senior Data Engineer to join the payments team in Berlin. You will build batch and "
        "streaming pipelines, own data quality checks and tune slow queries. We look for experience with spark, kafka, sql.")
OTHER = ("Acme is hiring a Senior Data Engineer to join the growth team in Berlin. You will model the warehouse, "
         "migrate legacy ETL jobs and support analysts with clean datasets. We look for experience with dbt, airflow, python.")


def test_norm_title_variants():
    assert norm_title("Sr. Data Eng. (m/w/d)") == "senior data engineer"
    assert norm_title("SENIOR DATA ENGINEER - Remote") == "senior data engineer"
    assert norm_title("Senior Data Engineer | Hybrid") == "senior data engineer"
    assert norm_title("Data Engineer") != norm_title("Senior Data Engineer")


def test_norm_company():
    assert norm_company("ACME INC") == norm_company("Acme Inc.") == "acme"


def test_truncated_repost_merges_but_other_team_does_not():
    trunc = " ".join(DESC.split()[:25]) + " ..."
    posts = [P("a", "Senior Data Engineer", DESC),
             P("b", "Sr. Data Engineer", "Posted via JobBoard A. " + trunc + " Easy apply in one click."),
             P("c", "Senior Data Engineer", OTHER),
             P("d", "Data Engineer", DESC)]
    c = cluster_postings(posts)
    assert c["a"] == c["b"]
    assert c["c"] != c["a"]  # same title, different job
    assert c["d"] != c["a"]  # different seniority
    assert containment(shingles(DESC), shingles(trunc)) == 1.0


def test_different_location_never_merges():
    c = cluster_postings([P("a", "Senior Data Engineer", DESC), P("b", "Senior Data Engineer", DESC, location="Paris")])
    assert c["a"] != c["b"]


def test_exact_baseline_and_scores():
    posts = [P("a", "Senior Data Engineer", DESC), P("b", "Sr. Data Engineer", DESC)]
    pred = exact_key_clusters(posts)
    s = pairwise_scores(pred, {"a": "j1", "b": "j1"})
    assert s["recall"] == 0.0 and s["pred_clusters"] == 2
    assert pairwise_scores({"a": "x", "b": "x"}, {"a": "j1", "b": "j1"})["f1"] == 1.0


def test_dedupe_quality_on_synthetic_feed(small_world):
    postings, truth, _ = small_world
    true = {p["posting_id"]: truth[p["posting_id"]]["job_id"] for p in postings}
    ours = pairwise_scores(cluster_postings(postings), true)
    base = pairwise_scores(exact_key_clusters(postings), true)
    assert ours["recall"] >= 0.98 and ours["precision"] >= 0.9
    assert ours["f1"] > base["f1"] + 0.3
