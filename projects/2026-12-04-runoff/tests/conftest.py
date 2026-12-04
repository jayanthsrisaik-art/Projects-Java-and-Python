import pytest
from fastapi.testclient import TestClient

from runoff.api import create_app
from runoff.store import Store


@pytest.fixture
def store(tmp_path):
    return Store(str(tmp_path / "t.db"))


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(str(tmp_path / "api.db")))
