"""Phase 1 tests: health checks and database read/write.

These tests use the real local PostgreSQL (start it with `docker compose up -d`).
"""

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.db import SessionLocal, get_db
from app.main import app
from app.models import ConnectionTest

client = TestClient(app)


def test_health_ok():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_health_db_ok_and_pgvector_enabled():
    response = client.get("/health/db")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "pgvector": "enabled"}


def test_health_db_returns_503_and_logs_when_database_fails(caplog: pytest.LogCaptureFixture):
    class BrokenSession:
        def execute(self, *args, **kwargs):
            raise RuntimeError("secret connection detail")

    app.dependency_overrides[get_db] = lambda: BrokenSession()
    try:
        response = client.get("/health/db")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json() == {"detail": "Database unavailable"}
    assert "secret connection detail" not in response.text  # not leaked to the caller
    assert "Database health check failed" in caplog.text  # but logged server-side


def test_db_write_and_read_back():
    response = client.post("/dev/db-test")
    assert response.status_code == 200
    body = response.json()
    record_id = body["written"]["id"]
    try:
        assert body["read_back"] == body["written"]
        assert body["total_records"] >= 1
    finally:
        # Clean up so tests do not leave rows behind.
        with SessionLocal() as db:
            row = db.get(ConnectionTest, record_id)
            if row:
                db.delete(row)
                db.commit()


def test_db_test_endpoint_hidden_outside_development(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "environment", "production")
    response = client.post("/dev/db-test")
    assert response.status_code == 404


def test_cors_blocks_unknown_origin():
    allowed = client.get("/health", headers={"Origin": "http://localhost:3000"})
    blocked = client.get("/health", headers={"Origin": "http://evil.example"})
    assert allowed.headers.get("access-control-allow-origin") == "http://localhost:3000"
    assert "access-control-allow-origin" not in blocked.headers
