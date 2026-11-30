import os
import pytest
from fastapi.testclient import TestClient

os.environ["SQLITE_PATH"] = "/tmp/test_procucev_v2.db"
if os.path.exists("/tmp/test_procucev_v2.db"):
    os.remove("/tmp/test_procucev_v2.db")

from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c
