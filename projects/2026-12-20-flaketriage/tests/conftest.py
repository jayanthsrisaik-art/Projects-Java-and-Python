import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from flaketriage import model as M  # noqa: E402
from flaketriage.benchmark import ingest_dir  # noqa: E402
from flaketriage.features import build_features  # noqa: E402
from flaketriage.simulate import WorldConfig, load_truth, simulate_world  # noqa: E402
from flaketriage.store import connect, load_repo, repos  # noqa: E402

SAMPLES = ROOT / "samples"
SMALL = WorldConfig(n_repos=4, n_commits=200)


@pytest.fixture(scope="session")
def small_world(tmp_path_factory):
    """A small simulated world ingested into SQLite: (conn, truth, rows_by_repo, dir)."""
    d = tmp_path_factory.mktemp("world")
    truth_path = simulate_world(SMALL, 7, d / "ci")
    conn = connect(d / "ci.db")
    ingest_dir(conn, d / "ci")
    rows = {r: build_features(load_repo(conn, r)) for r in repos(conn)}
    return conn, load_truth(truth_path), rows, d


@pytest.fixture(scope="session")
def trained_model(small_world, tmp_path_factory):
    """Logistic model trained on 3 repos, threshold set on the 4th; saved and reloaded."""
    _, truth, rows, _ = small_world
    names = sorted(rows)
    train = [r for n in names[:3] for r in rows[n]]
    val = rows[names[3]]
    tm = M.train_with_threshold("logreg", train, M.truth_labels(train, truth),
                                val, M.truth_labels(val, truth), 0.95)
    path = tmp_path_factory.mktemp("model") / "model.joblib"
    tm.save(path)
    return path


@pytest.fixture()
def sample_db(tmp_path):
    conn = connect(tmp_path / "s.db")
    ingest_dir(conn, SAMPLES / "junit")
    return conn
