"""Shared operations used by both the CLI and the HTTP API."""

from __future__ import annotations

import sqlite3

from .features import FailureRow, build_features
from .model import TrainedModel, triage
from .store import load_repo


class UnknownRun(LookupError):
    pass


def failure_rows_for_run(conn: sqlite3.Connection, run_id: str) -> list[FailureRow]:
    """Feature rows for the attempt-1 failures of one run, using only earlier history.

    Replays the repo's history up to this run's commit through the same
    FeatureBuilder used for training, so serving features match training.
    """
    row = conn.execute(
        "SELECT repo, seq FROM runs WHERE run_id = ? AND attempt = 1", (run_id,)
    ).fetchone()
    if row is None:
        raise UnknownRun(run_id)
    rows = build_features(load_repo(conn, row["repo"], max_seq=row["seq"]))
    return [r for r in rows if r.run_id == run_id]


def triage_run(conn: sqlite3.Connection, tm: TrainedModel, run_id: str) -> dict:
    rows = failure_rows_for_run(conn, run_id)
    results = triage(tm, rows)
    return {
        "run_id": run_id,
        "threshold": round(tm.threshold, 6),
        "failures": len(results),
        "investigate": sum(r["verdict"] == "investigate" for r in results),
        "rerun": sum(r["verdict"] == "rerun" for r in results),
        "results": sorted(results, key=lambda r: (-r["p_regression"], r["test_id"])),
    }
