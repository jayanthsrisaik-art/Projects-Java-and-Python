import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from monoscore.data import generate, time_split  # noqa: E402
from monoscore.scorecard import Scorecard  # noqa: E402


@pytest.fixture(scope="session")
def split():
    return time_split(generate(12_000, seed=3))


@pytest.fixture(scope="session")
def scorecard(split):
    train, _ = split
    return Scorecard().fit(train, train["default_12m"])
