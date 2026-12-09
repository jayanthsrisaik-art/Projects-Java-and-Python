import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sumcast.data import generate  # noqa: E402
from sumcast.hierarchy import Hierarchy, panel_from_frame  # noqa: E402


@pytest.fixture(scope="session")
def small_panel():
    return panel_from_frame(generate(seed=3, n_days=600, stores_per_region=(3, 2), open_day=300))


@pytest.fixture()
def hier():
    return Hierarchy.from_pairs([("a", "s1"), ("a", "s2"), ("b", "s3"), ("b", "s4"), ("b", "s5")])
