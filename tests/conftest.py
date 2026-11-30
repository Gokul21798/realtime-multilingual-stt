import os
import tempfile
import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings

_TEST_DB_PATH = os.path.join(tempfile.gettempdir(), "test_voxflow.db")
os.environ["SQLITE_PATH"] = _TEST_DB_PATH
if os.path.exists(_TEST_DB_PATH):
    os.remove(_TEST_DB_PATH)

get_settings.cache_clear()

from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    get_settings.cache_clear()
    with TestClient(app) as c:
        yield c
    get_settings.cache_clear()
