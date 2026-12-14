import os
import tempfile
from pathlib import Path

# Always use an isolated test database: never inherit DATABASE_URL from the environment
# (a production URL would otherwise be wiped by drop_all below).
TEST_DB_PATH = Path(tempfile.gettempdir()) / f"wgctl_test_{os.getpid()}.db"
os.environ["DATABASE_URL"] = f"sqlite:///{TEST_DB_PATH}"
os.environ["APP_SECRET_KEY"] = "pytest-secret-key-3f8b0c0e1d2a4c6b9f7e"
os.environ["ADMIN_USERNAME"] = "admin"
os.environ["ADMIN_PASSWORD"] = "Pytest-Admin-Pass-2026"
os.environ.pop("SESSION_SECRET_KEY", None)
os.environ["SESSION_COOKIE_SECURE"] = "false"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402

TEST_ADMIN_PASSWORD = os.environ["ADMIN_PASSWORD"]


@pytest.fixture()
def db():
    assert "wgctl_test_" in str(engine.url), "Refusing to run tests against non-test database"
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(db):
    with TestClient(app) as c:
        resp = c.post("/api/auth/login", json={"username": "admin", "password": TEST_ADMIN_PASSWORD})
        assert resp.status_code == 200
        yield c


@pytest.fixture()
def auth_headers():
    return {"X-Requested-With": "wgctl"}


@pytest.fixture(scope="session", autouse=True)
def cleanup_test_db():
    yield
    try:
        engine.dispose()
        TEST_DB_PATH.unlink(missing_ok=True)
    except OSError:
        pass
