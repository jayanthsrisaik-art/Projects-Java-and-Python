import json

from conftest import SAMPLES
from payband.store import _resolve_salary, build, connect, ingest_jsonl, ingest_records, job_detail


def _sample():
    return [json.loads(l) for l in (SAMPLES / "postings_sample.jsonl").read_text(encoding="utf-8").splitlines()]


def test_ingest_is_idempotent_and_detects_changes():
    conn = connect()
    assert ingest_jsonl(conn, SAMPLES / "postings_sample.jsonl") == {"inserted": 21}
    assert ingest_jsonl(conn, SAMPLES / "postings_sample.jsonl") == {"unchanged": 21}
    recs = _sample()
    recs[0]["salary_text"] = "$100,000 - $120,000"
    assert ingest_records(conn, recs[:2]) == {"updated": 1, "unchanged": 1}
    assert conn.execute("SELECT COUNT(*) FROM postings").fetchone()[0] == 21


def test_invalid_records_are_rejected():
    conn = connect()
    bad = dict(_sample()[0], posting_id="x1", country="USA")
    missing = {k: v for k, v in _sample()[1].items() if k != "title"}
    assert ingest_records(conn, [bad, missing]) == {"rejected": 2}


def test_build_matches_expected_sample_output():
    expected = json.loads((SAMPLES / "expected_build.json").read_text(encoding="utf-8"))
    conn = connect()
    ingest_jsonl(conn, SAMPLES / "postings_sample.jsonl")
    stats = build(conn)
    assert stats == expected["build_stats"]
    jobs = [dict(r) for r in conn.execute(
        "SELECT job_id,company,title_norm,location,n_postings,salary_kind,annual_usd_min,annual_usd_max,annual_usd_mid "
        "FROM jobs ORDER BY job_id")]
    assert jobs == expected["jobs"]
    # rebuilding gives the same result (no duplicates, deterministic ids)
    assert build(conn) == stats


def test_sample_dedupe_matches_truth():
    truth = json.loads((SAMPLES / "truth_sample.json").read_text(encoding="utf-8"))
    conn = connect()
    ingest_jsonl(conn, SAMPLES / "postings_sample.jsonl")
    build(conn)
    groups = {}
    for r in conn.execute("SELECT * FROM job_postings"):
        groups.setdefault(r["job_id"], set()).add(truth[r["posting_id"]]["job_id"])
    assert all(len(v) == 1 for v in groups.values())
    assert len(groups) == len({t["job_id"] for t in truth.values()})


def test_job_detail():
    conn = connect()
    ingest_jsonl(conn, SAMPLES / "postings_sample.jsonl")
    build(conn)
    jid = conn.execute("SELECT job_id FROM jobs WHERE n_postings = 4").fetchone()[0]
    d = job_detail(conn, jid)
    assert len(d["postings"]) == 4 and d["salary_kind"] == "range"
    assert job_detail(conn, "nope") is None


def _p(pid, source, kind, mid, conf=1.0, status="parsed"):
    return {"posting_id": pid, "source": source, "status": status, "kind": kind, "confidence": conf,
            "annual_usd_min": mid, "annual_usd_max": mid, "annual_usd_mid": mid}


def test_resolve_prefers_careers_point_salary_and_flags_conflict():
    r = _resolve_salary([_p("b", "boardA", "range", 100000), _p("a", "careers", "range", 130000),
                         _p("c", "boardB", "up_to", 150000)])
    assert r["salary_posting_id"] == "a" and r["salary_conflict"] == 1
    r = _resolve_salary([_p("b", "boardA", "up_to", 100000), _p("c", "boardB", "range", 90000, conf=0.3)])
    assert r["salary_kind"] == "up_to"  # low-confidence range ignored
    assert _resolve_salary([_p("a", "careers", None, None, conf=0.0, status="undisclosed")]) == {"salary_kind": None}
