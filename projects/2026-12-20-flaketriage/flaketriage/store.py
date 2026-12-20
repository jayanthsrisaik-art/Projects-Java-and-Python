"""SQLite storage for CI runs and test results, with idempotent ingest."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .junit import Run, TestResult

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id        TEXT NOT NULL,
    attempt       INTEGER NOT NULL,
    repo          TEXT NOT NULL,
    commit_sha    TEXT NOT NULL,
    seq           INTEGER NOT NULL,
    runner        TEXT NOT NULL,
    changed_paths TEXT NOT NULL,   -- JSON list
    started_at    TEXT NOT NULL,
    content_hash  TEXT NOT NULL,
    PRIMARY KEY (run_id, attempt)
);
CREATE INDEX IF NOT EXISTS runs_repo_seq ON runs(repo, seq, attempt);
CREATE TABLE IF NOT EXISTS results (
    run_id   TEXT NOT NULL,
    attempt  INTEGER NOT NULL,
    test_id  TEXT NOT NULL,
    status   TEXT NOT NULL CHECK (status IN ('pass','fail','error','skip')),
    duration REAL NOT NULL,
    message  TEXT NOT NULL,
    PRIMARY KEY (run_id, attempt, test_id),
    FOREIGN KEY (run_id, attempt) REFERENCES runs(run_id, attempt)
);
"""


class IngestConflict(Exception):
    """Same (run_id, attempt) already stored with different content."""


def connect(path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def ingest(conn: sqlite3.Connection, run: Run) -> bool:
    """Store a run. Returns True if new, False if an identical copy existed.

    Raises IngestConflict if the same (run_id, attempt) was stored with
    different content, or if run_id is reused for another repo/commit.
    """
    row = conn.execute(
        "SELECT content_hash FROM runs WHERE run_id = ? AND attempt = ?",
        (run.run_id, run.attempt),
    ).fetchone()
    if row is not None:
        if row["content_hash"] == run.content_hash:
            return False
        raise IngestConflict(
            f"run {run.run_id} attempt {run.attempt} already ingested with different content"
        )
    other = conn.execute(
        "SELECT repo, commit_sha, seq FROM runs WHERE run_id = ? LIMIT 1", (run.run_id,)
    ).fetchone()
    if other is not None and (other["repo"], other["commit_sha"], other["seq"]) != (
        run.repo, run.commit, run.seq,
    ):
        raise IngestConflict(f"run {run.run_id} already belongs to another repo/commit")
    with conn:
        conn.execute(
            "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?)",
            (
                run.run_id, run.attempt, run.repo, run.commit, run.seq, run.runner,
                json.dumps(run.changed_paths), run.started_at, run.content_hash,
            ),
        )
        conn.executemany(
            "INSERT INTO results VALUES (?,?,?,?,?,?)",
            [
                (run.run_id, run.attempt, r.test_id, r.status, r.duration, r.message)
                for r in run.results
            ],
        )
    return True


def load_repo(conn: sqlite3.Connection, repo: str, max_seq: int | None = None) -> list[Run]:
    """All runs of a repo ordered by (seq, attempt), with results attached."""
    q = "SELECT * FROM runs WHERE repo = ?"
    args: list = [repo]
    if max_seq is not None:
        q += " AND seq <= ?"
        args.append(max_seq)
    q += " ORDER BY seq, attempt, run_id"
    runs: dict[tuple[str, int], Run] = {}
    for r in conn.execute(q, args):
        runs[(r["run_id"], r["attempt"])] = Run(
            run_id=r["run_id"], attempt=r["attempt"], repo=r["repo"], commit=r["commit_sha"],
            seq=r["seq"], runner=r["runner"], changed_paths=json.loads(r["changed_paths"]),
            started_at=r["started_at"], content_hash=r["content_hash"],
        )
    if not runs:
        return []
    rq = (
        "SELECT res.* FROM results res JOIN runs ru USING (run_id, attempt) "
        "WHERE ru.repo = ?" + (" AND ru.seq <= ?" if max_seq is not None else "")
        + " ORDER BY res.test_id"
    )
    for r in conn.execute(rq, args):
        key = (r["run_id"], r["attempt"])
        if key in runs:
            runs[key].results.append(
                TestResult(r["test_id"], r["status"], r["duration"], r["message"])
            )
    return list(runs.values())


def repos(conn: sqlite3.Connection) -> list[str]:
    return [r[0] for r in conn.execute("SELECT DISTINCT repo FROM runs ORDER BY repo")]


FLAKY_TESTS_SQL = """
WITH first_fail AS (
    SELECT ru.repo, res.run_id, res.test_id
    FROM results res JOIN runs ru USING (run_id, attempt)
    WHERE ru.attempt = 1 AND res.status IN ('fail', 'error') AND ru.repo = :repo
),
retried AS (
    SELECT f.test_id,
           SUM(CASE WHEN r2.status = 'pass' THEN 1 ELSE 0 END) AS passed_on_retry,
           SUM(CASE WHEN r2.status IN ('fail', 'error') THEN 1 ELSE 0 END) AS failed_on_retry
    FROM first_fail f
    JOIN results r2 ON r2.run_id = f.run_id AND r2.test_id = f.test_id AND r2.attempt = 2
    GROUP BY f.test_id
),
executions AS (
    SELECT res.test_id,
           COUNT(*) AS runs,
           SUM(CASE WHEN res.status IN ('fail', 'error') THEN 1 ELSE 0 END) AS failures
    FROM results res JOIN runs ru USING (run_id, attempt)
    WHERE ru.attempt = 1 AND ru.repo = :repo
    GROUP BY res.test_id
)
SELECT e.test_id, e.runs, e.failures,
       ROUND(1.0 * e.failures / e.runs, 4) AS failure_rate,
       r.passed_on_retry, r.failed_on_retry
FROM executions e JOIN retried r USING (test_id)
WHERE r.passed_on_retry > 0
ORDER BY r.passed_on_retry DESC, failure_rate DESC, e.test_id
LIMIT :limit
"""


def flaky_tests(conn: sqlite3.Connection, repo: str, limit: int = 20) -> list[dict]:
    """Tests that failed and then passed on retry at the same commit, most often first."""
    return [dict(r) for r in conn.execute(FLAKY_TESTS_SQL, {"repo": repo, "limit": limit})]
