"""Security headers on every answer (Phase 10, step 3)."""

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.security.headers import HSTS, SecurityHeadersMiddleware


@pytest.fixture
def client():
    return TestClient(app)


def test_every_answer_carries_the_basic_headers(client):
    for response in (client.get("/health"), client.get("/api/projects"), client.get("/nowhere")):
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "no-referrer"
        assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


def test_api_answers_are_never_cached_by_shared_caches(client):
    assert client.get("/api/projects").headers["cache-control"] == "no-store"
    assert "cache-control" not in client.get("/health").headers


def test_a_refused_preflight_still_carries_them(client):
    response = client.options("/api/session", headers={"Origin": "https://x.example.test", "Access-Control-Request-Method": "POST"})
    assert response.headers["x-content-type-options"] == "nosniff"


def test_the_development_docs_pages_get_no_script_blocking_policy(client):
    response = client.get("/docs")  # served in development only
    if response.status_code == 200:
        assert "content-security-policy" not in response.headers


def _wrapped(hsts: bool):
    from fastapi import FastAPI

    inner = FastAPI()

    @inner.get("/api/x")
    def x():
        return {"ok": True}

    @inner.get("/api/own", )
    def own():
        from fastapi.responses import JSONResponse

        return JSONResponse({}, headers={"Cache-Control": "max-age=5", "X-Frame-Options": "SAMEORIGIN"})

    inner.add_middleware(SecurityHeadersMiddleware, hsts=hsts)
    return TestClient(inner)


def test_hsts_only_when_asked_for():
    assert _wrapped(True).get("/api/x").headers["strict-transport-security"] == HSTS
    assert "strict-transport-security" not in _wrapped(False).get("/api/x").headers


def test_a_header_the_application_set_is_not_overwritten():
    response = _wrapped(False).get("/api/own")
    assert response.headers["cache-control"] == "max-age=5"
    assert response.headers["x-frame-options"] == "SAMEORIGIN"
