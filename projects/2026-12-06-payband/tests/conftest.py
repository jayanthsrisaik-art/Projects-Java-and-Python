import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
SAMPLES = ROOT / "samples"


@pytest.fixture(scope="session")
def small_world():
    """A 700-job synthetic feed built into an in-memory DB (shared, read-only)."""
    from payband.generate import generate
    from payband.store import build, connect, ingest_records

    postings, truth = generate(n_jobs=700, seed=31)
    conn = connect()
    ingest_records(conn, postings)
    build(conn)
    return postings, truth, conn
