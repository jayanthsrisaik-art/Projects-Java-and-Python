import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from pvwatch import pipeline, sim, store  # noqa: E402

SAMPLES = os.path.join(ROOT, "samples")
EXPECTED = os.path.join(ROOT, "expected")


def load_samples(db_path):
    conn = store.connect(db_path)
    store.ingest_sites(conn, os.path.join(SAMPLES, "sites.csv"))
    store.ingest_weather(conn, os.path.join(SAMPLES, "weather.csv"))
    store.ingest_telemetry(conn, os.path.join(SAMPLES, "telemetry.csv"))
    return conn


@pytest.fixture(scope="session")
def sample_db(tmp_path_factory):
    """Sample fleet ingested and scored once per test session."""
    d = tmp_path_factory.mktemp("sample")
    path = str(d / "pv.db")
    conn = load_samples(path)
    pipeline.score(conn, "2025-05-01")
    conn.close()
    return path


@pytest.fixture(scope="session")
def clean_fleet(tmp_path_factory):
    """Small fault-free, tidy fleet: everything should score ~1.0."""
    d = str(tmp_path_factory.mktemp("clean"))
    cfg = sim.FleetConfig(seed=42, n_sites=6, n_regions=1, days=160, train_days=120, fault_free_share=1.0,
                          messy=False)
    sim.generate(d, cfg)
    return d, cfg


@pytest.fixture
def copy_db(sample_db, tmp_path):
    p = str(tmp_path / "copy.db")
    src = store.connect(sample_db)
    dst = store.connect(p)
    src.backup(dst)
    src.close()
    dst.close()
    return p


