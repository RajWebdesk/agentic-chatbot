"""Phase 10, step 1: request ids and structured logs (app/logging_setup.py)."""

import json
import logging
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.logging_setup import (
    ContextFilter, JsonFormatter, RequestContextMiddleware, bind_project, configure, current_request_id,
)
from app.main import app


@pytest.fixture
def probe():
    inner = FastAPI()

    @inner.get("/things/{thing_id}")
    def thing(thing_id: str):
        bind_project("11111111-1111-1111-1111-111111111111")
        logging.getLogger("app.probe").warning("inside the request")
        return {"request_id": current_request_id()}

    @inner.get("/boom")
    def boom():
        raise RuntimeError("secret detail")

    inner.add_middleware(RequestContextMiddleware)
    return TestClient(inner, raise_server_exceptions=False)


def request_lines(caplog):
    return [r for r in caplog.records if r.name == "app.request"]


def test_every_answer_carries_a_request_id_and_the_same_one_is_in_the_log(probe, caplog):
    caplog.set_level(logging.INFO)
    response = probe.get("/things/abc")
    rid = response.headers["X-Request-Id"]
    assert rid == response.json()["request_id"] and len(rid) >= 8
    inside = [r for r in caplog.records if r.name == "app.probe"]
    assert inside and inside[0].request_id == rid and inside[0].project_id == "11111111-1111-1111-1111-111111111111"


def test_the_request_line_has_the_route_template_status_and_time_but_never_the_real_path_or_query(probe, caplog):
    caplog.set_level(logging.INFO)
    probe.get("/things/real-customer-id-123?email=me@example.test&token=abc")
    line = request_lines(caplog)[-1]
    assert (line.method, line.route, line.status) == ("GET", "/things/{thing_id}", 200)
    assert isinstance(line.duration_ms, int) and line.project_id == "11111111-1111-1111-1111-111111111111"
    rendered = json.dumps({k: str(v) for k, v in vars(line).items()})
    assert "real-customer-id-123" not in rendered and "me@example.test" not in rendered and "token=abc" not in rendered


@pytest.mark.parametrize("supplied", ["abcd1234-efgh", "A" * 64, "0123456789abcdef"])
def test_a_plain_request_id_from_the_caller_is_kept(probe, supplied):
    assert probe.get("/things/x", headers={"X-Request-Id": supplied}).headers["X-Request-Id"] == supplied


@pytest.mark.parametrize("supplied", ["short", "a" * 65, "has space in it", 'quote"injection{"level":"CRITICAL"}', "line\\nbreak-attempt", ""])
def test_a_hostile_request_id_is_replaced_never_copied(probe, supplied):
    got = probe.get("/things/x", headers={"X-Request-Id": supplied}).headers["X-Request-Id"]
    assert got != supplied and len(got) == 32 and got.isalnum()


def test_two_requests_never_share_an_id(probe):
    assert len({probe.get("/things/x").headers["X-Request-Id"] for _ in range(20)}) == 20


def test_a_crash_is_still_logged_with_status_500_and_an_id(probe, caplog):
    caplog.set_level(logging.INFO)
    response = probe.get("/boom")
    assert response.status_code == 500
    assert request_lines(caplog)[-1].status == 500


def test_the_real_application_answers_with_a_request_id_even_for_unknown_paths_and_refusals():
    web = TestClient(app)
    for path in ("/health", "/no/such/path", "/api/me"):
        assert web.get(path).headers.get("X-Request-Id"), path
    preflight = web.options("/api/session", headers={"Origin": "https://shop.example.test", "Access-Control-Request-Method": "POST"})
    assert preflight.headers.get("X-Request-Id")


def test_the_real_application_lets_the_dashboard_read_the_request_id():
    response = TestClient(app).get("/health", headers={"Origin": "http://localhost:3000"})
    assert "x-request-id" in response.headers["access-control-expose-headers"].lower()


# ---------------------------------------------------------------- the JSON format


def test_json_lines_are_valid_and_carry_the_context(probe):
    record = logging.LogRecord("app.x", logging.ERROR, __file__, 1, "something %s", ("failed",), None)
    record.request_id, record.project_id = "r" * 8, str(uuid.uuid4())
    entry = json.loads(JsonFormatter().format(record))
    assert entry["message"] == "something failed" and entry["level"] == "ERROR" and entry["request_id"] == "r" * 8


def test_a_message_with_quotes_and_newlines_cannot_break_out_of_its_line():
    record = logging.LogRecord("app.x", logging.INFO, __file__, 1, 'a "quoted"\nline {"level":"CRITICAL"}', (), None)
    text = JsonFormatter().format(record)
    assert "\n" not in text and json.loads(text)["message"].startswith('a "quoted"')


def test_an_exception_is_included_as_a_field():
    try:
        raise ValueError("boom")
    except ValueError:
        import sys

        record = logging.LogRecord("app.x", logging.ERROR, __file__, 1, "failed", (), sys.exc_info())
    assert "ValueError: boom" in json.loads(JsonFormatter().format(record))["exception"]


def test_configure_switches_format_and_never_stacks_handlers():
    app_logger = logging.getLogger("app")
    before = list(app_logger.handlers)
    try:
        configure("json"), configure("json"), configure("text")
        assert len(app_logger.handlers) == 1 and isinstance(app_logger.handlers[0].formatter, logging.Formatter)
        configure("json")
        assert isinstance(app_logger.handlers[0].formatter, JsonFormatter)
        assert any(isinstance(f, ContextFilter) for f in app_logger.handlers[0].filters)
    finally:
        for handler in list(app_logger.handlers):
            app_logger.removeHandler(handler)
        for handler in before:
            app_logger.addHandler(handler)
