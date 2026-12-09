"""Unexpected crashes answer with a safe JSON 500 that the browser is allowed to read.

Found during the Phase 5 upload test: a crash inside the server came back WITHOUT CORS headers,
so the browser hid it and the page said "could not reach the server".
"""

import asyncio
import logging
import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.errors import UNEXPECTED_ERROR_ANSWER, CatchAllErrorsMiddleware
from app.main import app
from app.sessions import SESSION_ENDED

ALLOWED_ORIGIN = settings.cors_origins[0]
SECRET = "postgres://chatbot:hunter2@db/prod and customer jane@example.com"


@pytest.fixture
def crashing_route() -> Iterator[str]:
    """Temporarily adds a route that fails in an unexpected way (a plain RuntimeError)."""

    def boom():
        raise RuntimeError(SECRET)

    app.add_api_route("/__test/boom", boom)
    route = app.router.routes[-1]
    try:
        yield "/__test/boom"
    finally:
        app.router.routes.remove(route)


@pytest.fixture
def client() -> TestClient:
    return TestClient(app, raise_server_exceptions=False)  # a real browser sees the answer, not the crash


def test_an_unexpected_crash_gives_a_generic_json_500(client, crashing_route):
    response = client.get(crashing_route)
    assert response.status_code == 500
    assert response.json() == {"detail": UNEXPECTED_ERROR_ANSWER}


def test_the_crash_answer_never_contains_the_error_text(client, crashing_route):
    body = client.get(crashing_route).text
    assert "hunter2" not in body and "jane@example.com" not in body and "RuntimeError" not in body


def test_the_crash_answer_carries_cors_headers_so_the_browser_can_read_it(client, crashing_route):
    response = client.get(crashing_route, headers={"Origin": ALLOWED_ORIGIN})
    assert response.status_code == 500
    assert response.headers["access-control-allow-origin"] == ALLOWED_ORIGIN


def test_an_origin_that_is_not_allowed_still_gets_no_cors_header(client, crashing_route):
    response = client.get(crashing_route, headers={"Origin": "https://evil.example"})
    assert response.status_code == 500
    assert "access-control-allow-origin" not in response.headers


def test_the_cause_is_logged_for_the_developer(client, crashing_route, caplog):
    with caplog.at_level(logging.ERROR, logger="app.errors"):
        client.get(crashing_route)
    assert any("unhandled error" in r.message and "/__test/boom" in r.message for r in caplog.records)
    assert any(r.exc_info for r in caplog.records)  # with its stack trace


def test_expected_errors_are_not_changed_by_the_catch_all(client):
    # No session token (Phase 6): the chat endpoints answer their own 401, not the catch-all's 500.
    ended = client.get("/api/conversations/00000000-0000-0000-0000-0000000000ff/messages")
    assert ended.status_code == 401 and ended.json() == {"detail": SESSION_ENDED.message}
    invalid = client.get("/api/projects/not-a-uuid", headers={"X-Dev-User-Id": str(uuid.uuid4())})
    assert invalid.status_code == 422
    assert client.get("/health").json()["status"] == "ok"


# --- the middleware on its own (a tiny fake app, so every edge can be tried) ---


def run(middleware_app, scope):
    sent: list[dict] = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(middleware_app(scope, receive, send))
    return sent


HTTP = {"type": "http", "method": "GET", "path": "/x", "headers": [], "query_string": b""}


def test_a_crash_before_any_answer_becomes_a_500():
    async def failing(scope, receive, send):
        raise ValueError("nope")

    sent = run(CatchAllErrorsMiddleware(failing), HTTP)
    assert sent[0]["type"] == "http.response.start" and sent[0]["status"] == 500
    assert UNEXPECTED_ERROR_ANSWER.encode() in sent[1]["body"]


def test_a_crash_after_the_answer_started_is_not_hidden():
    async def half_answer(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        raise ValueError("broke mid-answer")

    with pytest.raises(ValueError):
        run(CatchAllErrorsMiddleware(half_answer), HTTP)


def test_a_normal_answer_passes_through_untouched():
    async def fine(scope, receive, send):
        await send({"type": "http.response.start", "status": 201, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    sent = run(CatchAllErrorsMiddleware(fine), HTTP)
    assert [m.get("status") for m in sent if m["type"] == "http.response.start"] == [201]
    assert sent[-1]["body"] == b"ok"


def test_non_http_traffic_such_as_startup_is_left_alone():
    seen = []

    async def lifespan_app(scope, receive, send):
        seen.append(scope["type"])

    run(CatchAllErrorsMiddleware(lifespan_app), {"type": "lifespan"})
    assert seen == ["lifespan"]


def test_the_catch_all_sits_inside_the_cors_layer():
    """CORS must wrap the catch-all, or the crash answer loses its CORS headers."""
    order = [m.cls.__name__ for m in app.user_middleware]
    assert order.index("CORSMiddleware") < order.index("CatchAllErrorsMiddleware")
