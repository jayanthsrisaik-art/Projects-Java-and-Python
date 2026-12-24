import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from uptimeledger.config import Config  # noqa: E402
from uptimeledger.ingest import create_schema  # noqa: E402

SAMPLES = ROOT / "samples"
EXPECTED = ROOT / "expected"


def make_config(**over):
    d = {
        "window": {"start": "2026-01-01T00:00:00Z", "end": "2026-01-01T01:00:00Z"},
        "stale_after_s": 150,
        "min_down_s": 90,
        "incident_merge_s": 300,
        "unknown_policy": "exclude",
        "services": {"api": {"regions": ["a", "b", "c"], "quorum": 2, "target": 0.99}},
    }
    d.update(over)
    return Config.from_dict(d)


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    create_schema(c)
    yield c
    c.close()
