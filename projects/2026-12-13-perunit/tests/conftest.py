import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from perunit.evaluate import run, train  # noqa: E402
from perunit.synth import generate  # noqa: E402


@pytest.fixture(scope="session")
def root() -> Path:
    return ROOT


@pytest.fixture(scope="session")
def evaluation():
    """The exact evaluation the README reports (seeded, deterministic)."""
    return run(n=8000, seed=7, challenge=ROOT / "samples/challenge_test.csv",
               dev=ROOT / "samples/challenge_dev.csv", verbose=False)


@pytest.fixture(scope="session")
def model(evaluation):
    return evaluation["_model"]


@pytest.fixture(scope="session")
def small_model():
    m = train(generate(1500, seed=3), seed=0)
    m.threshold = 0.9
    return m
