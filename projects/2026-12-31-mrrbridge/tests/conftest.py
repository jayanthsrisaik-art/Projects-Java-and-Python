import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from mrrbridge.loaders import EVENT_COLUMNS, Plan  # noqa: E402
from mrrbridge.reference import run_reference  # noqa: E402
from mrrbridge.sql_engine import run_sql  # noqa: E402

SAMPLES = ROOT / "samples"

PLANS = {
    "basic_m": Plan("basic_m", 1, 5000, "USD"),
    "team_y": Plan("team_y", 12, 120000, "USD"),
    "odd_y": Plan("odd_y", 12, 150, "USD"),
    "euro_m": Plan("euro_m", 1, 4000, "EUR"),
}


def ev(event_id, customer, sub, kind, eff, plan="", qty="", disc="", ing=None):
    row = dict(zip(EVENT_COLUMNS, [event_id, customer, sub, kind, eff, plan, str(qty),
                                   str(disc), ing or f"{eff}T09:00:00"]))
    return row


@pytest.fixture(params=["sql", "reference"])
def engine(request):
    return run_sql if request.param == "sql" else run_reference
