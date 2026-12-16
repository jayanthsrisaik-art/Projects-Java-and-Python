import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from failwarn.simulate import simulate  # noqa: E402


@pytest.fixture(scope="session")
def fleet():
    return simulate(n_machines=60, n_days=300, seed=3)


@pytest.fixture(scope="session")
def samples_dir():
    return ROOT / "samples"
